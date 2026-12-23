"""명사 정의·호출·가정의 검사와 실행 연결(docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §3).

명사는 함수와 같은 정의 경로(예산·근거·영수증·판본)를 쓴다. 여기서 더하는 것은 역할뿐이다.
어휘 이름은 이 파일에 없다 — 무엇이 명사인지는 정의(자료)가 말한다.
"""
from datetime import datetime
from difflib import get_close_matches
from functools import lru_cache
import re
import threading
import unicodedata

from common import expression_nouns as algebra
from common.expression_eval import Binding
from common.expression_parser import annotated_kinds, definition_key
from common.expression_things import NOUN_FIELDS, NounValue, Quantifier, Thing, contains_noun
import ibl_noun_open as undecided
import ibl_noun_period as period
from ibl_v2_ir import Fault, Node, digest
from ibl_v2_types import (BOOL, NEVER, NULL, NUMBER, TEXT, Type, UNKNOWN, alternatives, is_bare, join,
                          noun_type, rows_type, thing_type)
from ibl_noun_yields import spell

algebra.spell = spell       # 표기는 어휘의 선언이라 대수가 모른다 — 여기서 이어 준다.

EFFECTS = frozenset({'pure', 'read_external', 'model'})
NULL_ROLE = ("{role} 자리의 값이 null입니다(식별자가 없는 사물). 조건 없이 전부 읽지 않습니다. "
             "식별된 것만 거르거나, 조건을 빼려면 {role}을(를) 쓰지 마세요.")


# ── 정의 읽기 ─────────────────────────────────────────────────────────────────
def noun_roles(definition):
    if not definition.data.get('noun'):
        return {}
    out = {}
    for name, node in definition.data.get('annotations', {}).items():
        kinds = annotated_kinds(node)
        if kinds:
            out[name] = kinds
    return out


def _needs(definition, roles):
    """정해야 하는 역할들 — 하나라도 주면 된다. 기본값 없는 역할은 각각 필수다."""
    from ibl_v2_component import declaration
    try:
        needs = tuple(declaration(definition).get('needs', ()))
    except Fault:
        needs = ()
    required = tuple(r for r in roles if definition.data['params'].get(r) is None)
    return needs, required


@lru_cache(maxsize=1024)
def _signature(source):
    from ibl_v2_parser import parse
    try:
        node = next(s for s in parse(source).data['statements'] if s.kind == 'def' and s.data.get('noun'))
    except (Fault, StopIteration):
        return None
    return tuple(noun_roles(node).items())


def known_nouns(compiler, names):
    """부를 수 있는 명사의 이름 → 역할. 진단에만 쓴다."""
    from noun_scope import visible
    out = {}
    for name, key in visible(compiler.definitions or {}, getattr(compiler.definitions, 'project', None)).items():
        code = compiler.definitions[key]
        out[name[5:]] = dict(_signature(code) or ()) if isinstance(code, str) else {}
    for key, sid in names.items():
        if key.startswith('noun:'):
            out[key[5:]] = noun_roles(compiler.functions[sid])
    return out


def _bridge(compiler, names, wanted, actual):
    found = [n for n, roles in known_nouns(compiler, names).items()
             if any(set(k) & set(wanted) for k in roles.values()) and any(set(k) & set(actual) for k in roles.values())]
    return f" 두 종류를 잇는 명사: {', '.join(sorted(found)[:6])}." if found else ""


# ── 검사: 부르기 ──────────────────────────────────────────────────────────────
def _type_kinds(typ):
    """이 값이 담는 사물의 종류들. None = 실행 때 안다. 사물이 아니면 빈 집합."""
    out = set()
    for member in alternatives(typ):
        if member == NEVER or member.kind == 'Null':
            continue
        if member.kind == 'Quantifier':
            inner = _type_kinds(dict(member.fields)['of'])
        elif member.kind == 'Thing':
            inner = set(member.item) if member.item else None
        elif member.roles is not None:
            inner = set()
            for kinds in dict(member.roles).values():
                if not kinds:
                    return None
                inner |= set(kinds)
        elif member.kind == 'List':
            if member.positions == ():
                continue
            inner = _type_kinds(member.item or UNKNOWN)
        elif member.kind == 'Unknown':
            inner = None
        else:
            inner = set()
        if inner is None:
            return None
        out |= inner
    return out


def _check_group(compiler, node, noun, role, kinds, typ, names, passes):
    """역할 자리의 값 하나를 검사한다."""
    where = f"{noun}.{role}: "
    for member in alternatives(typ):
        if member == NEVER:
            continue
        if member.kind == 'Null':
            if typ.kind == 'Null' and not passes:
                compiler.issue(node, 'NULL_ROLE', noun + ': ' + NULL_ROLE.format(role=role))
        elif member.kind == 'Unknown':
            compiler.need(node, member, thing_type(kinds))
        elif member.kind == 'Quantifier':
            _check_group(compiler, node, noun, role, kinds, dict(member.fields)['of'], names, False)
        elif member.kind == 'Thing':
            if member.item and not set(member.item) & set(kinds):
                compiler.issue(node, 'KIND', f"{where}{algebra.kind_text(kinds)} 자리에 {algebra.kind_text(member.item)}을(를) "
                               "넣을 수 없습니다." + _bridge(compiler, names, kinds, member.item),
                               expected=list(kinds), actual=list(member.item))
        elif member.roles is not None:
            roles = dict(member.roles)
            fit = [r for r, own in roles.items() if not own or set(own) & set(kinds)]
            if roles and not fit:
                actual = [k for own in roles.values() for k in own or ()]
                compiler.issue(node, 'KIND', f"{where}{algebra.kind_text(kinds)} 자리에 [{algebra.role_text(roles)}] 를 "
                               "넣을 수 없습니다." + _bridge(compiler, names, kinds, actual),
                               expected=list(kinds), actual=actual)
            elif len(fit) > 1:
                compiler.issue(node, 'ROLE_AMBIGUOUS', f"{where}어느 역할인지 정해지지 않습니다. 뒤에 .역할 을 붙이세요: "
                               + ", ".join("." + r for r in fit), roles=fit)
        elif member.kind == 'List':
            if member.positions != ():
                _check_group(compiler, node, noun, role, kinds, member.item or UNKNOWN, names, True)
        elif member.kind == 'Record' and 'items' in dict(member.fields):
            _check_group(compiler, node, noun, role, kinds, dict(member.fields)['items'], names, False)
        elif member.kind == 'Record' and member.open:
            compiler.need(node, UNKNOWN, thing_type(kinds))
        else:
            compiler.issue(node, 'KIND', f"{where}사물이 필요하지만 {member}입니다. 글자·숫자는 "
                           f'thing("{kinds[0]}", 식별자)로 만들고, 행 목록은 사물이 든 칸을 고르세요.',
                           expected=list(kinds), actual=str(member))


def _passes(compiler, node, roles):
    """명사 본문이 자기 선택 역할을 그대로 넘기는 자리 — 거기서만 null이 '조건 없음'이다."""
    own = {}
    if compiler.stack:
        own = noun_roles(compiler.functions[compiler.stack[-1]])
    fields = node.data['params'].data.get('fields', {}) if node.data['params'].kind == 'record' else {}
    return sorted(role for role in roles if (expr := fields.get(role)) is not None and (
        expr.kind == 'ref' and expr.data['name'] in own or expr.kind == 'literal' and expr.data['value'] is None))


def _receiver(roles, params, given, kinds):
    """파이프 값이 들어갈 자리의 후보."""
    if not roles:
        return [next(iter(params))] if params and next(iter(params)) not in given else []
    return [r for r, own in roles.items() if r not in given and (kinds is None or not kinds or set(own) & kinds)]


def source_call(compiler, node, args, names, piped):
    from noun_scope import find, writer
    d, noun = node.data, node.data['action']
    key = 'noun:' + noun
    if d.get('target'):
        compiler.issue(node, 'TARGET_NODE', f"노드 지정 @{d['target']} 은 도구 호출에만 붙습니다.")
    if not d.get('symbol') and key not in names:
        key = find(compiler.definitions, key, writer(compiler, node))
    sid = d.get('symbol') or compiler.resolve_function(key, names)
    if not sid:
        conflict = getattr(compiler.definitions, 'conflicts', {}).get(key)
        if conflict:
            compiler.issue(node, 'DUPLICATE_LIBRARY',
                           f"같은 이름의 저장 정의가 여럿이라 고를 수 없습니다: {key} ({', '.join(conflict)})")
            return UNKNOWN
        nouns = known_nouns(compiler, names)
        near = get_close_matches(noun, nouns, 4, 0.5)
        near += [n for n, roles in nouns.items() if noun in roles and n not in near][:4]
        compiler.issue(node, 'UNKNOWN_NOUN', f"없는 명사: {noun}."
                       + (f" 비슷한 명사: {', '.join(near)}." if near else "")
                       + (f" 있는 명사: {', '.join(sorted(nouns)[:40])}." if nouns else ""), nouns=sorted(nouns)[:80])
        for typ in args.values():
            compiler.need(node, typ, UNKNOWN)
        return UNKNOWN
    d['symbol'] = sid
    definition = compiler.functions[sid]
    undecided.warn_call(compiler, node, noun, definition, sid)
    params, roles = definition.data['params'], noun_roles(definition)
    needs, required = _needs(definition, roles)
    ok = len(compiler.issues)
    if KNOWN_AT in args and KNOWN_AT not in params:
        compiler.need(node, args[KNOWN_AT], TEXT)
    spans = [name for name in period.PERIOD if name in args and period.implied(name, params)]
    for name in args.keys() - params.keys() - {KNOWN_AT, *spans}:
        near = get_close_matches(name, params, 2, 0.5)
        plain = [p for p in params if p not in roles]
        compiler.issue(node, 'UNKNOWN_ROLE', f"{noun}에 없는 역할입니다: {name}. 있는 역할: {algebra.role_text(roles)}."
                       + (f" 보통 인자: {', '.join(plain)}." if plain else "")
                       + (f" 비슷한 이름: {', '.join(near)}." if near else ""), roles=list(roles))
    passes = d['passes'] = _passes(compiler, node, roles)
    if piped is not None:
        kinds = _type_kinds(piped)
        fits = _receiver(roles, params, args, kinds)
        if len(fits) == 1:
            args[fits[0]] = piped
        elif kinds is not None or not fits:
            code = 'ROLE_AMBIGUOUS' if fits else 'KIND'
            compiler.issue(node, code, f"{noun}: 파이프 값이 들어갈 역할이 " + (
                "여럿입니다: " + ", ".join(fits) + ". 이름을 써서 넘기세요." if fits else
                f"없습니다. 있는 역할: {algebra.role_text(roles)}. 받은 종류: {algebra.kind_text(sorted(kinds or ()))}."
                + _bridge(compiler, names, [k for own in roles.values() for k in own], kinds or ())), roles=list(roles))
    fields = d['params'].data.get('fields', {}) if d['params'].kind == 'record' else {}
    quants, given = {}, set()
    for name, typ in args.items():
        site = fields.get(name, node)
        modes = {m.item[0] for m in alternatives(typ) if m.kind == 'Quantifier'}
        if name in roles:
            _check_group(compiler, site, noun, name, roles[name], typ, names, name in passes)
            if modes:
                quants[name] = modes
            if modes != {'none'} and typ.kind != 'Null':
                given.add(name)
        elif modes and name in params:
            compiler.issue(site, 'QUANTIFIER_NEEDS_ROLE', f"{noun}.{name}은(는) 역할이 아니라 보통 인자입니다. "
                           f"{'·'.join(sorted(modes))}는 역할 자리에서만 씁니다.")
    for name, default in params.items():
        if default is None and name not in roles and name not in args and not d.get('open_arguments'):
            compiler.issue(node, 'MISSING_ARGUMENT', f"필수 인자 누락: {name}")
    known = d.get('open_arguments') or any(t.kind == 'Unknown' for t in args.values()) or piped is not None
    if sid not in getattr(compiler, 'supposed_rows', ()) and len(compiler.issues) == ok and not known:
        lacking = [r for r in required if r not in given]
        if lacking or needs and not given & set(needs):
            compiler.issue(node, 'NEEDS_ROLE', f"{noun}은(는) 전부 셀 수 없습니다. "
                           + ('·'.join(lacking) + "을(를) 정하세요." if lacking else '·'.join(needs) + " 중 하나를 정하세요.")
                           + (f" 비워 부를 수 있게 하려면 정의에서 역할 뒤에 =null을 적으세요. 그리고 이 명사는 {undecided.MARK} — "
                              + undecided.text(definition) if undecided.is_open(definition) else ''),
                           needs=list(lacking or needs), roles=list(roles))
    project = d.get('project')
    if quants:
        role, modes = next(iter(quants.items()))
        others = [r for r in roles if r not in quants]
        if project is None or project in quants:
            compiler.issue(node, 'QUANTIFIER_NEEDS_ROLE', f"{noun}: {'·'.join(sorted(modes))}는 무엇을 세는지 정해야 합니다. "
                           "뒤에 .역할 을 붙이세요: " + ", ".join("." + r for r in others), roles=others)
        elif project in roles and any('through' in m for m in quants.values()) \
                and not set(roles[role]) & set(roles[project]):
            compiler.issue(node, 'KIND', f"{noun}: through는 종류가 같은 두 역할 사이에서만 되풀이합니다. "
                           f"{role}:{algebra.kind_text(roles[role])} · {project}:{algebra.kind_text(roles[project])}")
    result = definition_type(compiler, sid, {k: t for k, t in args.items() if k in params and k not in roles}, node)
    period.check(compiler, node, noun, [] if sid in getattr(compiler, 'supposed_rows', ()) else spans, args, result)
    return result


def definition_type(compiler, sid, plain, call=None):
    """본문이 받을 수 있는 역할 조합마다 검사한다. `needs` 가 있으면 그중 하나는 null 이 아니다."""
    definition = compiler.functions[sid]
    roles = noun_roles(definition)
    needs, required = _needs(definition, roles)
    bare = {r: noun_type({r: kinds}, bare=True) for r, kinds in roles.items()}
    free = {r: bare[r] if r in required else join(bare[r], NULL) for r in roles}
    result = NEVER
    for sure in [r for r in needs if r in roles] or [None]:
        types = {**plain, **free, **({sure: bare[sure]} if sure else {})}
        result = join(result, compiler.function(sid, types, call))
    return result


# ── 검사: 정의 ────────────────────────────────────────────────────────────────
def definition_result(compiler, node, result, effects):
    """본문의 효과와 돌려주는 행을 역할 선언과 맞춰 본다. 결과의 형을 돌려준다."""
    name, roles = node.data['name'], noun_roles(node)
    needs, _ = _needs(node, roles)
    for role in roles:
        if role in (*NOUN_FIELDS, 'judgment') or role == 'assumed' and undecided.is_open(node):
            compiler.issue(node, 'RESERVED', f"역할 이름으로 쓸 수 없습니다: {role}")
    for role in needs:
        if role not in roles:
            compiler.issue(node, 'UNKNOWN_ROLE', f"{name}의 needs에 없는 역할입니다: {role}. "
                           f"있는 역할: {algebra.role_text(roles)}")
    if effects - EFFECTS:
        reason = ("효과를 증명할 수 없는 호출이 있습니다. op를 글자로 고정하거나 읽기만 하는 낱말을 쓰세요."
                  if 'unknown' in effects else "명사의 본문은 읽기만 합니다. 쓰기는 명사를 부르는 쪽에서 하세요.")
        compiler.issue(node, 'NOUN_EFFECT', f"{name}: {reason}", effects=sorted(effects - EFFECTS))
    out = NEVER
    for member in alternatives(result):
        if member != NEVER:
            out = join(out, _member_rows(compiler, node, name, roles, member))
    if 'model' in effects and out != NEVER:
        marked = NEVER
        for member in alternatives(out):
            if member.roles is not None:
                member = _with_field(member, 'judgment', BOOL)
            marked = join(marked, member)
        out = marked
    return UNKNOWN if out == NEVER else out


def _with_field(typ, key, value):
    from dataclasses import replace
    return replace(typ, fields=(*typ.fields, (key, value)))


def _member_rows(compiler, node, name, roles, member):
    if member.kind == 'Unknown':
        compiler.need(node, member, Type('List', item=UNKNOWN))
        return noun_type(roles) if roles else UNKNOWN
    if member.roles is not None and not roles:
        return member
    rows = rows_type(member)
    if rows.kind != 'List':
        if rows.kind == 'Record' and rows.open or rows.kind == 'Unknown':
            compiler.need(node, UNKNOWN, Type('List', item=UNKNOWN))
            return noun_type(roles) if roles else UNKNOWN
        compiler.issue(node, 'NOUN_ROW', f"{name}의 본문은 행 목록을 돌려주어야 하지만 {member}입니다.")
        return noun_type(roles)
    if rows.positions == ():
        return noun_type(roles)
    items = [t for t in alternatives(rows.item or UNKNOWN) if t != NEVER]
    if not roles:
        kinds = _type_kinds(rows)
        if kinds is None and all(t.kind in ('Thing', 'Unknown') for t in items):
            return UNKNOWN
        if kinds and all(t.kind == 'Thing' for t in items):
            if len(kinds) == 1:
                return noun_type({next(iter(kinds)): tuple(kinds)}, bare=True)
        compiler.issue(node, 'NOUN_ROW', f"{name}: 역할이 없는 명사는 다른 명사의 답이나 한 종류의 사물 목록을 돌려줍니다. "
                       '행을 돌려주려면 인자에 역할을 적으세요: ($논문:"논문"=null).')
        return UNKNOWN
    row = NEVER
    for item in items:
        if item.kind == 'Thing' and len(roles) == 1:
            role, = roles
            item = Type('Record', ((role, item),), open=False)
        if item.kind == 'Unknown':
            compiler.need(node, item, Type('Record'))
            row = UNKNOWN
            continue
        if item.kind != 'Record':
            compiler.issue(node, 'NOUN_ROW', f"{name}의 행은 역할 칸을 가진 Record여야 하지만 {item}입니다.")
            continue
        fields = dict(item.fields)
        for role, kinds in roles.items():
            if role not in fields:
                if not item.open:
                    compiler.issue(node, 'NOUN_ROW', f"{name}의 행에 역할 칸 {role}이(가) 없습니다. 돌려준 칸: "
                                   + ", ".join(fields), roles=list(roles))
                continue
            for value in alternatives(fields[role]):
                if value.kind == 'Unknown':
                    compiler.need(node, value, thing_type(kinds))
                elif value.kind == 'Thing' and (not value.item or set(value.item) & set(kinds)):
                    continue
                elif value.kind not in ('Null', 'Never'):
                    compiler.issue(node, 'NOUN_ROW', f"{name}.{role} 칸에는 {algebra.kind_text(kinds)} 사물이 필요하지만 "
                                   f'{value}입니다. thing("{kinds[0]}", 식별자, 표시)로 만드세요.')
        row = join(row, item)
    return noun_type(roles, row=None if row in (NEVER, UNKNOWN) else row)


# ── 검사: 칸 접근·내장 함수·표 동사 ───────────────────────────────────────────
def access(compiler, node, base, key):
    """명사값의 `.역할`. 역할이 아니면 None — 봉투의 보통 칸으로 읽는다."""
    roles = dict(base.roles)
    if key in roles:
        return noun_type({key: roles[key]}, bare=True)
    if key in dict(base.fields):
        return None
    if not roles or base.open:
        return noun_type({key: None}, bare=True) if not roles else None
    item = dict(base.fields).get('items', UNKNOWN).item
    value = item is not None and item.kind == 'Record' and key in dict(item.fields)
    compiler.issue(node, 'UNKNOWN_ROLE', f"역할이 없습니다: {key}. 있는 역할: {algebra.role_text(roles)}."
                   + (f" {key}은(는) 행의 값입니다 — map(값.items, ($r)=>$r.{key})로 읽으세요." if value else ""),
                   roles=list(roles))
    return UNKNOWN


def builtin_type(compiler, node, name, types):
    nodes = node.data['args']
    if name == 'thing':
        kind = types[0].literal if types and types[0].kind == 'Text' else None
        if types and types[0].kind not in ('Text', 'Unknown'):
            compiler.issue(nodes[0], 'KIND', 'thing의 첫 인자는 종류 이름입니다. 예: thing("논문", 식별자, 제목).')
        ident = types[1] if len(types) > 1 else UNKNOWN
        for member in alternatives(ident):
            if member.kind not in ('Text', 'Number', 'Null', 'Unknown', 'Never'):
                compiler.issue(nodes[1], 'KIND', f"thing의 식별자는 Text 또는 Number이지만 {member}입니다.")
        kinds = (unicodedata.normalize("NFC", kind.strip()),) if isinstance(kind, str) else None
        if ident.kind == 'Null':
            return NULL
        out = thing_type(kinds)
        return join(out, NULL) if any(m.kind == 'Null' for m in alternatives(ident)) else out
    if name == 'why':
        if types and not any(t.roles is not None or t.kind == 'Unknown' for t in alternatives(types[0])):
            compiler.issue(nodes[0], 'KIND', f"why의 첫 인자는 명사값이지만 {types[0]}입니다.")
        return Type('List', item=Type('List', item=Type('Record', (('noun', TEXT), ('row', Type('Record'))), open=False)))
    value, site = types[-1], nodes[-1]
    if name == 'atleast':
        compiler.need(nodes[0], types[0], NUMBER)
    if value.kind in ('Text', 'Number', 'Bool', 'Callable', 'Null'):
        compiler.issue(site, 'KIND', f"{name}에는 사물이나 명사값이 필요하지만 {value}입니다.")
    return Type('Quantifier', (('of', value),), item=(name,))


def set_type(compiler, node, name, types):
    """같은 종류의 명사값끼리의 집합 연산. 명사값이 없으면 None."""
    if not any(m.roles is not None for t in types for m in alternatives(t)):
        return None
    role, kinds, seen = None, set(), None
    for site, typ in zip(node.data['args'], types):
        for member in alternatives(typ):
            if member.roles is None:
                continue
            roles = dict(member.roles)
            if len(roles) > 1:
                compiler.issue(site, 'ROLE_AMBIGUOUS', f"{name}: 어느 역할인지 정해지지 않습니다. 뒤에 .역할 을 붙이세요: "
                               + ", ".join("." + r for r in roles), roles=list(roles))
            elif roles and role is None:
                role = next(iter(roles))
        own = _type_kinds(typ)
        if own is None:
            kinds = None
        elif own:
            if seen and not own & seen:
                compiler.issue(site, 'KIND', f"{name}: {algebra.kind_text(sorted(seen))}과(와) "
                               f"{algebra.kind_text(sorted(own))}은(는) 종류가 달라 함께 셀 수 없습니다.")
            seen = seen or own
            if kinds is not None:
                kinds |= own
    return noun_type({role: tuple(sorted(kinds)) if kinds else None} if role else {}, bare=bool(role))


KNOWN_AT = 'known_at'
ROW_ARGS = ('items', 'left', 'right', 'inputs')


def table_call(runtime, node, args, spec):
    """표 동사 — 행은 보통 표로 다루고, 사물과 남은 역할을 결과에 되돌린다."""
    from dataclasses import replace
    from ibl_v2_types import rows_value
    given = args.value
    core = spec.contract.get('adapter', {}).get('protocol') == 'core-table/2'
    sources = []
    for name in ROW_ARGS:
        value = given.get(name)
        sources += [v for v in (value if isinstance(value, list) and name != 'items' or
                                isinstance(value, list) and value and isinstance(value[0], NounValue) else [value])
                    if isinstance(v, NounValue)]
    if core:
        if 'items' in given:
            args = Binding({**given, 'items': rows_value(given['items'])}, args.evidence)
        result = runtime._invoke_spec(node, args, spec)
        value = result.value
    elif contains_noun(given):
        held = []

        def invoke(value):
            held.append(runtime._invoke_spec(node, Binding(value, args.evidence), spec))
            return held[0].value
        value = algebra.carried(given, invoke)
        result = held[0]
    else:
        return runtime._invoke_spec(node, args, spec)
    if sources:
        value = algebra.retain(sources[0], value, *sources[1:])
    return replace(result, value=value) if value is not result.value else result


def table_type(given, result):
    """`table_call` 이 돌려줄 형. 도구 결과의 열을 모르면 남았을 수 있는 역할을 모두 싣고, 실제 유무는 실행이 본다."""
    from dataclasses import replace
    sources = []
    for name in ROW_ARGS:
        typ = given.get(name, UNKNOWN)
        members = (typ.positions or (typ.item,)) if typ.kind == 'List' and typ.roles is None else (typ,)
        sources += [m for m in members if m is not None and m.roles is not None]
    if not sources:
        return result
    if len(sources) == 1:
        kept = retain_type(sources[0], result)
        if kept.roles is not None:
            return kept
    item = result.item if result.kind == 'List' else dict(result.fields).get('items', UNKNOWN).item \
        if result.kind == 'Record' else None
    if result.kind != 'Record' or (item is not None and item.kind not in ('Unknown', 'Record')) \
            or (item is not None and item.kind == 'Record' and not item.open):
        return result
    roles = {}
    for source in sources:
        for role, kinds in () if is_bare(source) else source.roles:
            before = roles.get(role, ())
            roles[role] = None if kinds is None or before is None else tuple(dict.fromkeys((*before, *kinds)))
    if not roles:
        return result
    known = {**(dict(item.fields) if item is not None else {}), **{r: thing_type(k) for r, k in roles.items()}}
    row = Type('Record', tuple(known.items()), open=True)
    typ = noun_type(roles, bare=False, row=row)
    return replace(typ, open=True)


def retain_type(source, result):
    """표 동사를 지난 결과의 형에 남은 역할을 얹는다(실행의 `retain` 과 같은 규칙)."""
    from dataclasses import replace
    if source.roles is None or result.kind not in ('Record', 'List'):
        return result
    item = result.item if result.kind == 'List' else dict(result.fields).get('items', UNKNOWN).item
    if item is None:
        return result
    if is_bare(source):
        roles = source.roles if item.kind == 'Thing' else ()
    else:
        fields = dict(item.fields) if item.kind == 'Record' else {}
        roles = tuple((r, k) for r, k in source.roles if r in fields and all(
            m.kind in ('Thing', 'Null') for m in alternatives(fields[r])))
    if not roles:
        return result
    if result.kind == 'List':
        return noun_type(dict(roles), bare=is_bare(source), row=item)
    fields = {**dict(result.fields), 'roles': Type('Record'), 'as_of': TEXT, 'source_complete': BOOL}
    return replace(result, fields=tuple(fields.items()), roles=roles)


# ── 검사: 가정 ────────────────────────────────────────────────────────────────
def source_suppose(compiler, node, env, names, readonly):
    from noun_scope import find, writer
    from ibl_v2_semantic import frame_summary
    value, targets = node.data['value'], {}
    if value.kind != 'record' or any(k is None for k, _ in value.data.get('entries', [])):
        compiler.issue(value, 'SUPPOSE', '[suppose:{명사:{add:[행], remove:[조건], rows:[행]}}] — 명사 이름을 그대로 적으세요.')
        fields = {}
    else:
        fields = value.data['fields']
    whole = set()
    for name, change in fields.items():
        key = 'noun:' + name
        sid = compiler.resolve_function(key if key in names else find(compiler.definitions, key, writer(compiler, node)), names)
        if not sid:
            nouns = known_nouns(compiler, names)
            near = get_close_matches(name, nouns, 4, 0.5)
            compiler.issue(change, 'UNKNOWN_NOUN', f"없는 명사: {name}."
                           + (f" 비슷한 명사: {', '.join(near)}." if near else ""), nouns=sorted(nouns)[:80])
            continue
        targets[name] = sid
        if change.kind == 'record' and all(k is not None for k, _ in change.data.get('entries', [])):
            bad = set(change.data['fields']) - {'add', 'remove', 'rows'}
            if bad or not change.data['fields']:
                compiler.issue(change, 'SUPPOSE', f"{name}: 가정은 add(더하기)·remove(빼기)·rows(통째로 바꾸기)입니다."
                               + (f" 받은 것: {', '.join(sorted(bad))}" if bad else ""))
            if 'rows' in change.data['fields'] or 'add' in change.data['fields'] and undecided.is_open(compiler.functions[sid]):
                whole.add(sid)
    node.data['targets'] = targets
    compiler.container_value(value)
    compiler.visit(value, env, names, readonly)
    outer = getattr(compiler, 'supposed_rows', frozenset())
    compiler.supposed_rows = outer | whole
    try:
        result, effects, _ = frame_summary(compiler, lambda: compiler.visit(node.data['body'], env.copy(), names, readonly))
    finally:
        compiler.supposed_rows = outer
    if effects - EFFECTS:
        compiler.issue(node, 'SUPPOSE_EFFECT', "가정한 세계 안에서는 읽고 계산만 합니다. 실제 일은 블록 밖에서 다시 확인하고 하세요.",
                       effects=sorted(effects - EFFECTS))
    return result


# ── 실행 ─────────────────────────────────────────────────────────────────────
class _Entry:
    __slots__ = ('done', 'failed', 'result')

    def __init__(self):
        self.done, self.failed, self.result = threading.Event(), False, None


class NounSpace:
    """실행 하나의 명사 답 — 같은 명사를 같은 인자로 다시 부르면 처음 읽은 것을 쓴다."""

    def __init__(self):
        self.lock, self.memo, self.versions, self.reach, self.seen, self.alike = threading.RLock(), {}, {}, {}, {}, None
        self.told = {}          # 이 실행의 원천 읽기가 닿은, 사람이 확인한 같음·다름
        self.spelled = {}       # (종류, 물은 글자) → 원천의 식별자. 이 실행에서 배운 것
        self.known, self.missing = set(), {}    # 원천이 내놓은 사물 · 물었지만 원천이 모르거나 확인하지 못한 것
        self.assumed = {}       # 가정으로 채운 답의 사건 → 그 명사들(ibl_noun_open)
        self.left = {}          # 종류가 달라 빼고 물은 자리 {명사.역할: {used, left_out}}

    def shared(self, runtime, key, compute):
        while True:
            with self.lock:
                entry = self.memo.get(key)
                owner = entry is None
                if owner:
                    entry = self.memo[key] = _Entry()
            if owner:
                try:
                    entry.result = compute()
                    return entry.result
                except BaseException:
                    entry.failed = True     # 실패는 답이 아니다 — 다음 호출이 새로 읽는다.
                    with self.lock:
                        self.memo.pop(key, None)
                    raise
                finally:
                    entry.done.set()
            while not entry.done.wait(0.05):
                runtime.check_cancelled(force=True)
            if not entry.failed:
                return entry.result

    def leave(self, where, used, left):
        """맞는 것만 쓴 자리를 적는다. 같은 자리에서 여러 번이면 가장 많이 뺀 것을 남긴다."""
        with self.lock:
            before = self.left.get(where)
            if before is None or sum(before['left_out'].values()) < sum(left.values()):
                self.left[where] = {'at': where, 'used': used, 'left_out': dict(left)}

    def version(self, key):
        with self.lock:
            self.versions[key] = self.versions.get(key, -1) + 1
            return self.versions[key]

    def same(self, runtime):
        """확인된 같음. 이 실행이 무언가를 쓴 뒤에는 다시 읽는다."""
        stamp = len(runtime.reuse_writes)
        with self.lock:
            if self.alike is None or self.alike[0] != stamp:
                import noun_observations
                from noun_library import said
                same = noun_observations.groups([(*asked, ident) for asked, ident in self.spelled.items()])
                self.alike = stamp, same, algebra.Apart(noun_observations.parts(), same), said()
            return self.alike[1]

    def learn(self, kind, asked, action):
        """원천이 알아들은 표기를 적는다 — 이 뒤의 거르기와 견주기가 한 사물로 본다."""
        import noun_observations
        with self.lock:
            fresh = {one: ident for one, ident in asked.items() if self.spelled.get((kind, one)) != ident}
            if not fresh:
                return
            self.spelled.update({(kind, one): ident for one, ident in fresh.items()})
            self.alike = None
            noun_observations.spell(kind, fresh, action=action)

    def apart(self, runtime):
        """확인된 다름. 같음과 한 번에 읽는다."""
        with self.lock:
            self.same(runtime)
            return self.alike[2]

    def confirmed(self, runtime):
        with self.lock:
            self.same(runtime)
            return self.alike[3]

    def touch(self, runtime, rows):
        """사람이 확인한 것에 닿은 원천 행 — 명사로 읽지 않으면 확인이 입혀지지 않으므로 결과에 그 사실을 알린다."""
        with self.lock:
            apart = self.apart(runtime)
            left = [r for r in self.confirmed(runtime) if (r['relation'], r['seq']) not in self.told]
            if not left:
                return
            cells = [{(v['kind'], apart.rep(v['kind'], v['id'])) for v in row.values() if isinstance(v, Thing)} for row in rows]
            for r in left:
                need = {(r['kind'], apart.rep(r['kind'], r['a']))} if r['relation'] == '같음' else {
                    (r['kind'], apart.rep(r['kind'], r['id'])), (r['in_kind'], apart.rep(r['in_kind'], r['in_id']))}
                if any(need <= cell for cell in cells):
                    self.told[r['relation'], r['seq']] = r

    def reads(self, definition):
        """본문과 기본값이 실제로 보는 인자."""
        with self.lock:
            if definition.id not in self.seen:
                from ibl_v2_repair_graph import walk
                self.seen[definition.id] = frozenset(
                    n.data['name'] for part in (definition.data['body'], *filter(None, definition.data['params'].values()))
                    for n in walk(part) if n.kind == 'ref')
            return self.seen[definition.id]

    def depends(self, plan, symbol):
        """이 명사가 거쳐 갈 수 있는 정의들. None = 값으로 받은 호출이 있어 정적으로 모른다."""
        with self.lock:
            if symbol in self.reach:
                return self.reach[symbol]
        from ibl_v2_repair_graph import walk
        found, pending, opaque = set(), [symbol], False
        while pending:
            current = pending.pop()
            if current in found or current not in plan.functions:
                continue
            found.add(current)
            for child in walk(plan.functions[current]):
                target = child.data.get('symbol')
                if target:
                    pending.append(target)
                pending.extend(child.data.get('applications', {}))
                opaque = opaque or child.kind == 'named_call'
        result = None if opaque else frozenset(found)
        with self.lock:
            self.reach[symbol] = result
        return result


class _Layer:
    __slots__ = ('changes', 'identity')

    def __init__(self, changes, identity):
        self.changes, self.identity = changes, identity


def _incomplete(runtime, roots):
    pending, seen = list(roots), set()
    with runtime.lock:
        while pending:
            eid = pending.pop()
            if eid in seen:
                continue
            seen.add(eid)
            event = runtime.trace[eid - 1]
            if event.get('incomplete') or event.get('bounded'):
                return True
            pending.extend(event['parents'])
    return False


def _role_rows(noun, roles, rows, tick):
    """행을 역할 선언과 맞춘다. 행 객체는 그대로 둔다 — 근거가 원천 행을 가리킨다."""
    single = next(iter(roles)) if len(roles) == 1 else None
    out = []
    for index, row in enumerate(rows):
        if not index % 256:
            tick()
        if isinstance(row, Thing) and single:
            row = {single: row}
        if not isinstance(row, dict) or isinstance(row, Thing):
            raise Fault('NOUN_ROW', f"{noun}의 행은 역할 칸을 가진 Record입니다.", details={'row': index})
        for role, kinds in roles.items():
            value = row.get(role)
            if role not in row:
                raise Fault('NOUN_ROW', f"{noun}의 행에 역할 칸 {role}이(가) 없습니다.",
                            details={'row': index, 'fields': list(row)[:20]})
            if value is not None and not isinstance(value, Thing):
                raise Fault('NOUN_ROW', f'{noun}.{role} 칸에는 사물이 필요합니다. thing("{kinds[0]}", 식별자, 표시)로 만드세요.',
                            details={'row': index})
            if value is not None and value['kind'] not in kinds:
                raise Fault('KIND', f"{noun}.{role}: {algebra.kind_text(kinds)} 칸에 {value['kind']}이(가) 들어 있습니다.",
                            details={'row': index})
        out.append(row)
    return out


def _shape(noun, roles, value, tick):
    """본문이 돌려준 값을 이 명사의 답으로."""
    source = value if isinstance(value, NounValue) else None
    rows = value.get('items') if isinstance(value, dict) else value
    if not isinstance(rows, list):
        raise Fault('NOUN_ROW', f"{noun}의 본문은 행 목록을 돌려주어야 합니다.")
    when = source['as_of'] if source else ''
    complete = source.complete if source else True
    extra = source.extra if source else None
    lineage = ('rows', source) if source and source.lineage is not None else ('base',)
    if roles:
        shaped = _role_rows(noun, roles, rows, tick)
        if source and source.bare:
            lineage = ('base',)
        return NounValue(shaped, roles, noun=noun, as_of=when, complete=complete, lineage=lineage, extra=extra)
    if source:
        return NounValue(rows, source.roles, noun=noun, bare=source.bare, as_of=when, complete=complete,
                         lineage=lineage, extra=extra)
    kinds = {t['kind'] for t in rows if isinstance(t, Thing)}
    if len(kinds) > 1 or not all(isinstance(t, Thing) for t in rows):
        raise Fault('NOUN_ROW', f"{noun}: 역할이 없는 명사는 다른 명사의 답이나 한 종류의 사물 목록을 돌려줍니다.")
    return NounValue(list(dict.fromkeys(rows)), {k: (k,) for k in kinds}, noun=noun, bare=bool(kinds),
                     lineage=('base',))


def _matches(pattern, row):
    from common.value_semantics import values_equal
    if isinstance(pattern, Thing) or isinstance(row, Thing):
        return pattern == row
    for key, wanted in pattern.items():
        if key not in row:
            return False
        actual = row[key]
        if isinstance(actual, Thing):
            if actual not in algebra.members(wanted).things:
                return False
        elif not values_equal(actual, wanted):
            return False
    return True


def _supposed(noun, roles, value, changes, tick):
    """가정을 바깥 블록부터 차례로 입힌다."""
    for change in changes:
        before = value
        if change.get('rows') is not None:
            fresh = _shape(noun, roles, change['rows'], tick)
            value = fresh.with_rows(fresh.rows, lineage=('base',))
            before = value
        rows = value.rows
        remove = algebra.list_view(change.get('remove')) or []
        for pattern in remove:
            if not isinstance(pattern, dict) or not pattern:
                raise Fault('SUPPOSE', f"{noun}: remove에는 뺄 행의 조건(Record)이나 사물을 적습니다.")
            if not isinstance(pattern, Thing):
                strange = [k for k in pattern if k not in value.roles and rows and not any(
                    isinstance(r, dict) and k in r for r in rows)]
                if strange:
                    raise Fault('UNKNOWN_ROLE', f"{noun}에 없는 칸입니다: {', '.join(strange)}. 있는 역할: "
                                f"{algebra.role_text(value.roles)}")
        if remove:
            kept = []
            for index, row in enumerate(rows):
                if not index % 256:
                    tick()
                if not any(_matches(pattern, row) for pattern in remove):
                    kept.append(row)
            rows = kept
        added = algebra.list_view(change.get('add')) or []
        if added:
            extra = _shape(noun, roles or ({} if value.bare or not value.roles else value.roles), added, tick)
            rows = [*rows, *extra.rows]
            if not value.roles:
                value = extra
        if rows is not value.rows or before is not value:
            value = value.with_rows(rows, lineage=('supposed', before))
    return value


def suppose(runtime, node, env):
    from common.expression_ops import callable_identity
    given = runtime.eval(node.data['value'], env)
    changes = {}
    for name, change in algebra.canonical(given.value, runtime.nouns.same(runtime)).items():
        if not isinstance(change, dict) or not change or set(change) - {'add', 'remove', 'rows'}:
            raise Fault('SUPPOSE', f"{name}: 가정은 add·remove·rows 를 가진 Record입니다.", node)
        for part, rows in change.items():
            if not isinstance(algebra.list_view(rows), list):
                raise Fault('SUPPOSE', f"{name}.{part}은(는) 행 목록입니다.", node)
        changes[node.data['targets'][name]] = change
    layer = _Layer(changes, digest(callable_identity(given.value)))
    previous = getattr(runtime.local, 'supposed', ())
    runtime.local.supposed = (*previous, layer)
    try:
        return runtime.frame(node.data['body'], env.copy()).controlled(given.evidence)
    finally:
        runtime.local.supposed = previous


def call(runtime, node, args, piped):
    """명사 부르기 — 인자를 역할·한정·보통 인자로 가르고, 본문의 답을 대수에 넘긴다."""
    d, noun = node.data, node.data['action']
    definition = runtime.plan.functions[d['symbol']]
    params, roles = definition.data['params'], noun_roles(definition)
    given = {k: args.select(k) for k in args.value}
    outer = getattr(runtime.local, KNOWN_AT, None)
    at = _known_at(given.pop(KNOWN_AT).value if KNOWN_AT in given and KNOWN_AT not in params else outer, noun, node)
    if at and KNOWN_AT in params and (KNOWN_AT not in given or given[KNOWN_AT].value is None):
        given[KNOWN_AT] = Binding(at)     # 원천에 이력이 있는 명사는 그 시점을 제 인자로 받는다.
    spans = {name: given.pop(name) for name in period.PERIOD if name in given and period.implied(name, params)}
    if piped is not None:
        kinds = {t['kind'] for t in algebra.members(piped.value, None, f"{noun}: ").things} if roles else None
        fits = _receiver(roles, params, given, kinds)
        if len(fits) != 1:
            raise Fault('ROLE_AMBIGUOUS' if fits else 'KIND', f"{noun}: 파이프 값이 들어갈 역할을 정할 수 없습니다. "
                        f"있는 역할: {algebra.role_text(roles)}. 이름을 써서 넘기세요.", node)
        given[fits[0]] = piped
    unknown = given.keys() - params.keys()
    if unknown:
        raise Fault('UNKNOWN_ROLE', f"{noun}에 없는 역할입니다: {', '.join(sorted(unknown))}. "
                    f"있는 역할: {algebra.role_text(roles)}", node, details={'roles': list(roles)})
    fixed, quants, plain, same = {}, {}, {}, runtime.nouns.same(runtime)
    # 종류가 섞인 묶음에서 맞는 것만 써도 되는가(docs/IBL_THING_JOIN_DESIGN_2026_12_22.md §4). "하나라도"와 atleast 는
    # 덜 찾을 뿐이다. every·through 는 물은 범위가 줄고, none 은 곁의 역할만 줄어도 "없음"이 거짓이 된다.
    lenient = not any(isinstance(b.value, Quantifier) and b.value.mode == 'none' for b in given.values())

    def group(role, value, allowed):
        found = algebra.members(value, roles[role], f"{noun}.{role}: ", partial=lenient and allowed)
        if found.left:
            runtime.nouns.leave(f'{noun}.{role}', len(found.things), found.left)
        return found
    apart = runtime.nouns.apart(runtime)
    for name, binding in given.items():
        value = binding.value
        if name in roles and not isinstance(value, Quantifier):
            value = algebra.canonical(value, same)
        if name not in roles:
            if isinstance(value, Quantifier):
                raise Fault('QUANTIFIER_NEEDS_ROLE', f"{noun}.{name}은(는) 역할이 아닙니다.", node)
            plain[name] = binding
        elif value is None:
            if name not in d.get('passes', ()):
                raise Fault('NULL_ROLE', noun + ': ' + NULL_ROLE.format(role=name), node)
        elif isinstance(value, Quantifier):
            if value.value is None:
                raise Fault('NULL_ROLE', noun + ': ' + NULL_ROLE.format(role=name), node)
            quants[name] = value.mode, value.count, group(name, algebra.canonical(value.value, same), value.mode == 'atleast')
        else:
            fixed[name] = group(name, value, True)
    out = d.get('project')
    if quants and (out is None or out in quants or out not in roles):
        raise Fault('QUANTIFIER_NEEDS_ROLE', f"{noun}: 무엇을 세는지 정하세요. 뒤에 .역할 을 붙입니다: "
                    + ", ".join("." + r for r in roles if r not in quants), node)
    layers = getattr(runtime.local, 'supposed', ())
    changes = [layer.changes[d['symbol']] for layer in layers if d['symbol'] in layer.changes]
    whole = any(c.get('rows') is not None for c in changes)
    if undecided.is_open(definition):
        whole = undecided.filled(noun, definition, changes, node)
    needs, required = _needs(definition, roles)
    read = runtime.nouns.reads(definition)
    bounds = {name: b.value for name, b in (*spans.items(), *((n, plain[n]) for n in period.PERIOD if n in plain))}
    evidence = set(args.evidence) | (piped.evidence if piped is not None else frozenset())

    def fetch(pushed):
        lacking = [r for r in required if r not in pushed]
        if lacking and not whole:
            raise Fault('NEEDS_ROLE', f"{noun}은(는) 전부 셀 수 없습니다. {'·'.join(lacking)}을(를) 정하세요.", node)
        values = {**plain, **{role: Binding(None) for role in roles if role not in pushed},
                  # 본문이 보지 않는 역할은 넘기지 않는다 — 어느 쪽에서 물어도 같은 읽기를 함께 쓴다.
                  **{role: Binding(apart.asked(group.value(role, roles[role])) if role in read else None)
                     for role, group in pushed.items()}}
        value, roots = _answer(runtime, node, definition, roles, values, layers, changes, whole,
                               None if KNOWN_AT in params else at)
        evidence.update(roots)
        if bounds:
            value = period.within(runtime, node, noun, value, bounds, own=bounds.keys() - spans.keys())
        now = runtime.nouns.same(runtime)
        if now is not same:     # 읽는 동안 원천이 "그 번호는 이 사물"이라고 알려 주었다.
            for group in (*pushed.values(), *fixed.values(), *(q[2] for q in quants.values())):
                group.settle(now)
        return value

    result = algebra.select(fetch, roles, fixed, quants, out, noun=noun, needs=() if whole else needs,
                            tick=runtime.expression_tick)
    return Binding(result, frozenset(evidence))


def _known_at(value, noun, node):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d(T.*)?", value):
        raise Fault('NO_HISTORY', f'{noun}: known_at은 그때의 날짜입니다. 예: known_at:"2026-11-01".', node)
    return value


def past(runtime, node, args, spec, at):
    """`known_at` 안의 원천 읽기 — 지금의 원천 대신 그때까지의 관측을 쓴다."""
    from ibl_noun_yields import noun_value, remembered
    contract, key, rows = spec.contract, f"{node.data['node']}:{node.data['action']}", {}
    asked = node.data.get('yields', ())
    for noun in asked:
        if (found := remembered(contract, args.value, noun, at)) is not None:
            rows[noun] = noun_value(contract, args.value, noun, found)
    if not rows:
        why = ("검색어로 고른 결과는 그때의 검색을 되살릴 수 없습니다. 역할(대상)로 물으세요." if asked else
               "이 원천은 지금의 모습만 압니다. 이력이 든 원천이면 정의에 $known_at 인자를 두고 직접 거르세요.")
        raise Fault('NO_HISTORY', f"{key}: {at}에 알던 것을 알 수 없습니다. {why}", node)
    eid = runtime.event(node, 'recalled', args.evidence, action=key, known_at=at,
                        rows={noun: len(found.rows) for noun, found in rows.items()})
    return Binding({'items': [], **rows}, frozenset({eid}))


def _answer(runtime, node, definition, roles, values, layers, changes, whole, at=None):
    from common.expression_ops import Builtin, CallableRef, Closure, callable_identity
    symbol, noun = node.data['symbol'], node.data['action']
    space = runtime.nouns
    if layers:
        reach = space.depends(runtime.plan, symbol)
        if reach is not None and not any(isinstance(b.value, (Closure, CallableRef, Builtin)) for b in values.values()):
            layers = tuple(layer for layer in layers if reach & layer.changes.keys())
    request = digest(callable_identity({k: b.value for k, b in sorted(values.items())}))
    supposed = tuple(layer.identity for layer in layers)
    # 앞에서 무언가를 썼으면 세계가 바뀌었을 수 있다 — 그 뒤의 물음은 새로 읽는다.
    key = symbol, request, supposed, len(runtime.reuse_writes), at

    def compute():
        local = runtime.local
        saved = {k: getattr(local, k, None) for k in ('route', 'counts', 'components', 'control', KNOWN_AT)}
        # 좌표는 먼저 부른 자리가 아니라 물음 자체로 정한다 — 병렬·재개에서 같은 영수증을 찾는다.
        address = 'noun', symbol, digest([request, supposed] + ([at] if at else []))
        local.route, local.counts = ((*address, space.version(address)),), {}
        local.components, local.control = (symbol,), frozenset()
        local.known_at = at
        try:
            started = at or datetime.now().astimezone().isoformat(timespec='seconds')
            if whole:
                # 본문 없는 명사에 더하기만 한 세계는 아는 것의 일부다 — 통째로 준 rows 는 _supposed 가 완전하다고 되돌린다.
                value, roots = NounValue([], roles, noun=noun, lineage=('base',), complete=not undecided.is_open(definition)), frozenset()
            else:
                virtual = Node('call', node.start, node.end, {'node': 'noun', 'action': 'noun:' + noun, 'symbol': symbol})
                try:
                    bound = runtime.call_function(virtual, Binding.record(values))
                except Fault as exc:
                    undecided.through(exc, noun)
                    raise
                value = algebra.canonical(space.apart(runtime).value(_shape(noun, roles, bound.value, runtime.expression_tick)), space.same(runtime))
                roots = bound.evidence
                if not value['as_of']:
                    dict.__setitem__(value, 'as_of', started)
                if value.complete and _incomplete(runtime, roots):
                    value = value.with_rows(value.rows, lineage=value.lineage, complete=False)
                if 'model' in runtime.plan.function_contracts.get(symbol, {}).get('effects', ()):
                    value['judgment'] = True
            if changes:
                value = _supposed(noun, roles, value, algebra.canonical(changes, space.same(runtime)), runtime.expression_tick)
                if not value['as_of']:
                    value['as_of'] = started
            if undecided.is_open(definition):
                roots = undecided.assume(runtime, node, noun, roots)
            if space.assumed and (found := undecided.names(runtime, roots)):
                value['assumed'] = found
            return value, roots
        finally:
            for name, old in saved.items():
                setattr(local, name, old if old is not None or name == KNOWN_AT else () if name != 'control' else frozenset())
            if saved['counts'] is None:
                local.counts = {}

    return space.shared(runtime, key, compute)
