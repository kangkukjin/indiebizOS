"""Structural types shared by edition 2 preflight and boundary guards."""
from common.foreign_ref import ForeignRef
from common.expression_things import NounValue, Quantifier, Thing
from dataclasses import dataclass
from functools import cached_property, lru_cache
import hashlib
from decimal import Decimal
from ibl_v2_ir import Unit, ResultValue, Fault
from ibl_v2_expr import Builtin, Closure
from common.expression_ops import CallableRef
from common.expression_modules import MATCH_FIELDS


@dataclass(frozen=True, eq=False, repr=False)
class Type:
    kind: str
    fields: tuple = ()
    item: object = None
    open: bool = True
    # Optional refinement of an existing List, not a new value/wire type.
    # None means unknown length/order; () is a known empty list.
    positions: tuple | None = None
    # Observed (not declared) field names of an open Record: fixture/usage
    # traces from data/ibl_return_shapes.json. Access outside them is a
    # compile warning, never an error; join drops the marker.
    observed: bool = False
    # Optional refinement of Text/Bool: the value is known at compile time (literal,
    # a variable bound to one, a default, a specialized argument, a static
    # f-string). Not a new type — display, fingerprints and compatibility are
    # unchanged, and join drops it. Consumers that need a statically known
    # identity (declared write resources) read it via static_text (70회차 B70-2).
    literal: object = None
    # Finite selector values survive control-flow joins without becoming code.
    choices: tuple | None = None
    # 명사값의 역할 → 종류들((이름, (종류, …)|None), …). 봉투 Record 의 정련이며 새 값 형이 아니다.
    roles: tuple | None = None

    @cached_property
    def _key(self):
        # A List shares its children with both item and positions. Expanding
        # repr/hash recursively turns a small DAG into an exponential tree.
        def ref(value):
            if isinstance(value, Type):
                return value._key
            if isinstance(value, tuple):
                return tuple(ref(v) for v in value)
            return value
        value = (self.kind, ref(self.fields), ref(self.item), self.open,
                 ref(self.positions), self.observed, self.literal, self.choices, ref(self.roles))
        return hashlib.sha256(repr(value).encode()).digest()

    def __hash__(self):
        return hash(self._key)

    def __eq__(self, other):
        if not isinstance(other, Type):
            return NotImplemented
        # Fingerprints are a fast rejection/order key, never equality proof.
        pending, seen = [(self, other)], set()
        while pending:
            left, right = pending.pop()
            if left is right:
                continue
            pair = (id(left), id(right))
            if pair in seen:
                continue
            seen.add(pair)
            if isinstance(left, Type) and isinstance(right, Type):
                if left._key != right._key:
                    return False
                pending.extend(zip(
                    (left.kind, left.fields, left.item, left.open, left.positions, left.observed, left.literal, left.choices, left.roles),
                    (right.kind, right.fields, right.item, right.open, right.positions, right.observed, right.literal, right.choices, right.roles)))
            elif isinstance(left, tuple) and isinstance(right, tuple):
                if len(left) != len(right):
                    return False
                pending.extend(zip(left, right))
            elif left != right:
                return False
        return True

    def __str__(self):
        # Diagnostics need a bounded view; the complete refinements stay on
        # the type and are still checked. Never use this display for ordering.
        budget = [2048, 256]
        def show(typ, depth=0):
            if budget[0] <= 0 or budget[1] <= 0 or depth > 32:
                return "…"
            budget[1] -= 1
            def text(value):
                part = value[:max(0, budget[0])]
                budget[0] -= len(part)
                return part + ("…" if len(part) < len(value) else "")
            def parts(values, separator):
                out = []
                for value in values:
                    if out:
                        out.append(text(separator))
                    if budget[0] <= 0 or budget[1] <= 0:
                        out.append("…")
                        break
                    out.append(value())
                return "".join(out)
            if typ.kind == "Union":
                return parts((lambda t=t: show(t, depth + 1) for t in typ.item), " | ")
            if typ.kind == "Thing":
                return text("사물" + (f"<{'|'.join(typ.item)}>" if typ.item else ""))
            if typ.roles is not None:
                return text("명사값(" + ", ".join(f"{r}:{'|'.join(k) if k else '?'}" for r, k in typ.roles) + ")")
            if typ.kind == "Record" and typ.observed:
                return text("Record⟨관측: " + "·".join(k for k, _ in typ.fields) + "⟩")
            if typ.kind == "Record" and typ.fields:
                return text("{") + parts(
                    (lambda k=k, v=v: text(k + ": ") + show(v, depth + 1) for k, v in typ.fields),
                    ", ") + text("}")
            if isinstance(typ.item, Type):
                return text(typ.kind + "<") + show(typ.item, depth + 1) + text(">")
            return text(typ.kind)
        return show(self)

    def __repr__(self):
        return f"Type({self!s})"


UNKNOWN, UNIT_T, BOOL = Type("Unknown"), Type("Unit"), Type("Bool")
NUMBER, TEXT, NULL = Type("Number"), Type("Text"), Type("Null")
# Internal bottom: a refinement proved that no value can reach this path.
# This is neither Unknown nor a runtime/declarable value type.
NEVER = Type("Never")


def thing_type(kinds=None):
    return Type("Thing", item=tuple(kinds) if kinds else None)


def noun_type(roles, *, bare=False, row=None):
    """명사값의 형 — 닫힌 봉투에 역할 정련을 얹는다. row 는 역할 밖의 값 칸을 아는 만큼만 싣는다."""
    if bare:
        (kinds,) = roles.values() if len(roles) == 1 else (None,)
        item = thing_type(kinds)
    else:
        known = dict(row.fields) if row is not None and row.kind == "Record" else {}
        known.update({role: thing_type(kinds) for role, kinds in roles.items()})
        item = Type("Record", tuple(known.items()), open=row is None or row.kind != "Record" or row.open)
    return Type("Record", (("items", Type("List", item=item)), ("roles", Type("Record")),
                           ("as_of", TEXT), ("source_complete", BOOL)), open=False,
                roles=tuple((role, tuple(kinds) if kinds else None) for role, kinds in roles.items()))


def is_bare(typ):
    items = dict(typ.fields).get("items")
    return bool(typ.roles is not None and items and items.item and items.item.kind == "Thing")


def listed(typ):
    """목록을 읽는 자리에 온 명사값은 그 행이다 — 분기마다 푼다. 다른 레코드 봉투는 풀지 않는다."""
    if typ.kind == "Union":
        result = NEVER
        for member in alternatives(typ):
            result = join(result, listed(member))
        return result
    return dict(typ.fields)["items"] if typ.roles is not None else typ


def rows_type(typ):
    """행 목록 자리의 봉투를 해소한다. 분기마다 해소하되 잘못된 갈래도 보존한다."""
    if typ.kind == "Union":
        result = NEVER
        for member in alternatives(typ):
            result = join(result, rows_type(member))
        return result
    if typ.kind == "Record":
        items = dict(typ.fields).get("items")
        if items is not None and items.kind == "List":
            return items
        if items is not None and items.kind == "Unknown":
            # items 의 타입을 모르는 봉투(결과 계약 없는 스크립트·도구에서 온 값)는 실행 때 확인한다 — 모르는 것을
            # 틀린 것으로 거절하면, 그런 값을 돌려주는 함수의 결과를 표 연산에 바로 이을 수 없다(2026-12-05 전수: 1건).
            return Type("List", item=UNKNOWN)
    return typ


def rows_value(value):
    if isinstance(value, dict) and isinstance(value.get("items"), list):
        return value["items"]
    return value


def alternatives(typ):
    """Leaf alternatives, including older nested union representations."""
    if typ.kind == "Union":
        for member in typ.item:
            yield from alternatives(member)
    else:
        yield typ


def static_text(typ):
    """The compile-time Text value, or None when it depends on execution."""
    if typ is not None and typ.kind == "Text" and isinstance(typ.literal, str):
        return typ.literal
    return None


def static_value(typ, unknown=None):
    """컴파일 때 아는 값 — 글자·수·참거짓, 그리고 그것들로만 이루어진 닫힌 레코드·자리 고정 목록.

    모르면 `unknown` 을 돌려준다. 여러 인자로 이루어진 자원 정체(조회 열쇠·작업 참조)의 재료다."""
    if typ is None:
        return unknown
    if typ.kind in ("Text", "Number", "Bool"):
        return unknown if typ.literal is None else typ.literal
    if typ.kind == "Record" and not typ.open:
        fields = {k: static_value(v, _UNKNOWN_VALUE) for k, v in typ.fields}
        return unknown if any(v is _UNKNOWN_VALUE for v in fields.values()) else fields
    if typ.kind == "List" and typ.positions is not None:
        items = [static_value(v, _UNKNOWN_VALUE) for v in typ.positions]
        return unknown if any(v is _UNKNOWN_VALUE for v in items) else items
    return unknown


_UNKNOWN_VALUE = object()


@lru_cache(maxsize=8192)
def plain(typ):
    """The same type without compile-time literal values, at every depth."""
    if not isinstance(typ, Type) or typ.kind == "Callable":
        return typ
    item = tuple(plain(t) for t in typ.item) if isinstance(typ.item, tuple) else plain(typ.item)
    positions = None if typ.positions is None else tuple(plain(t) for t in typ.positions)
    return Type(typ.kind, tuple((k, plain(v)) for k, v in typ.fields), item, typ.open, positions, typ.observed, roles=typ.roles)


@lru_cache(maxsize=8192)
def join(left, right):
    if left == NEVER:
        return right
    if right == NEVER:
        return left
    if left == right:
        return left
    if left.kind == right.kind == "Record" and left.roles != right.roles:
        return Type("Union", item=tuple(sorted(set(alternatives(left)) | set(alternatives(right)), key=_order_key)))
    if left.kind == right.kind == "Record" and not left.open and not right.open:
        a, b = dict(left.fields), dict(right.fields)
        discriminated = any(a[k].kind == b[k].kind == "Bool"
                            and a[k].literal is not None and b[k].literal is not None
                            and a[k].literal != b[k].literal for k in a.keys() & b.keys())
        if discriminated or a.keys() != b.keys():
            return Type("Union", item=tuple(sorted({left, right}, key=_order_key)))
    if left.kind == right.kind == "Text":
        a = (left.literal,) if left.literal is not None else left.choices
        b = (right.literal,) if right.literal is not None else right.choices
        if a is not None and b is not None and len(set(a) | set(b)) <= 64:
            return Type("Text", choices=tuple(sorted(set(a) | set(b))))
    if left.kind == right.kind and left.kind not in {"Record", "List", "Union"}:
        # Paths that meet with different known values only know the type; the
        # shape (field order, positions) is the one they had without values.
        left, right = plain(left), plain(right)
        if left == right:
            return left
    if left.kind == right.kind == "List":
        # An empty branch contributes no element, not an unknown element.
        if left.positions == () and right.positions != ():
            return Type("List", item=right.item)
        if right.positions == () and left.positions != ():
            return Type("List", item=left.item)
        positions = None
        if (left.positions is not None and right.positions is not None
                and len(left.positions) == len(right.positions)):
            positions = tuple(join(a, b) for a, b in zip(left.positions, right.positions))
        return Type("List", item=join(left.item, right.item), positions=positions)
    if left.kind == right.kind == "Record":
        a, b = dict(left.fields), dict(right.fields)
        keys = a if tuple(a) == tuple(b) else sorted(a.keys() & b.keys())
        return Type("Record", tuple((k, join(a[k], b[k])) for k in keys), open=left.open or right.open,
                    roles=left.roles)
    if "Unknown" in (left.kind, right.kind):
        return UNKNOWN
    members = set(alternatives(left)) | set(alternatives(right))
    return Type("Union", item=tuple(sorted(members, key=_order_key)))


def _order_key(typ):
    return typ.kind, typ._key


def ordered_list(types):
    """Keep the ordered slots as well as the common element upper bound."""
    positions = tuple(types)
    item = positions[0] if positions else UNKNOWN
    for typ in positions[1:]:
        item = join(item, typ)
    return Type("List", item=item, positions=positions)


def concat_lists(left, right):
    """Concatenation appends positions; control-flow join combines alternatives."""
    if left.positions is not None and right.positions is not None:
        return ordered_list(left.positions + right.positions)
    return Type("List", item=join(left.item, right.item))


def infer(value):
    if isinstance(value, ForeignRef):
        return Type("ForeignRef")
    if isinstance(value, Unit):
        return UNIT_T
    if value is None:
        return NULL
    if type(value) is bool:
        return Type("Bool", literal=value)
    if isinstance(value, (int, float, Decimal)):
        return NUMBER
    if isinstance(value, str):
        return TEXT
    if isinstance(value, list):
        return ordered_list(infer(v) for v in value)
    if isinstance(value, Thing):
        return Type("Thing", item=(value["kind"],))
    if isinstance(value, NounValue):
        return noun_type({r: tuple(k) or None for r, k in value.roles.items()}, bare=value.bare)
    if isinstance(value, Quantifier):
        return Type("Quantifier", (("of", infer(value.value)),), item=(value.mode,))
    if isinstance(value, dict):
        return Type("Record", tuple((k, infer(v)) for k, v in value.items()), open=False)
    if isinstance(value, Builtin):
        return Type("Callable", item=("builtin", value.name))
    if isinstance(value, (Closure, CallableRef)):
        return Type("Callable")
    if isinstance(value, ResultValue):
        return Type("Result", item=infer(value.value) if value.ok else UNKNOWN)
    return UNKNOWN


def declared(spec):
    if isinstance(spec, dict) and set(spec) == {'$callable'}:
        value = spec['$callable']
        if not isinstance(value, dict) or set(value) != {'params', 'result', 'effects'}:
            raise ValueError('$callable은 params·result·effects를 선언합니다.')
        params = value['params']
        if isinstance(params, list):
            params = tuple(declared(v) for v in params)
        elif isinstance(params, dict):
            params = Type('Record', tuple((k, declared(v)) for k,v in params.items()), open=False)
        else:
            raise ValueError('콜백 params는 위치 목록 또는 명명 Record입니다.')
        effects = value['effects']
        if not isinstance(effects, list) or not effects or set(effects) - {'pure', 'read_external', 'write_external', 'model', 'unknown'}:
            raise ValueError('콜백 effects가 잘못되었습니다.')
        return Type('Callable', item=('requirement', params, declared(value['result']), tuple(sorted(effects))))
    if isinstance(spec, dict) and set(spec) == {'$result'}:
        return Type('Result', item=declared(spec['$result']))
    if isinstance(spec, dict) and set(spec) == {"$list"}:
        return Type("List", item=declared(spec["$list"]))
    if isinstance(spec, dict):
        # `$closed: true` — 이 Record 는 선언한 칸이 전부다(선언 밖 이름 접근은 검사에서 MISSING_FIELD).
        # 기본은 열린 Record(옛 봉투는 선언 밖 칸을 싣는다). 항상 같은 칸을 돌려주는 도구만 닫는다 —
        # 실행 중에야 드러나는 없는 칸은 이미 일으킨 부작용을 남긴 채 프로그램을 끝낸다(긴문장 26회차 L26-1).
        closed = spec.get("$closed") is True
        return Type("Record", tuple((k, declared(v)) for k, v in spec.items() if k != "$closed"), open=not closed)
    if not isinstance(spec, str):
        raise ValueError("타입 선언은 문자열 또는 Record입니다.")
    if spec.endswith("?"):
        return join(declared(spec[:-1]), NULL)
    for kind in ("List", "Result"):
        if spec.startswith(kind + "<") and spec.endswith(">"):
            return Type(kind, item=declared(spec[len(kind) + 1:-1]))
    if "|" in spec:
        values = [declared(s.strip()) for s in spec.split("|")]
        result = values[0]
        for value in values[1:]:
            result = join(result, value)
        return result
    if spec not in {"Unknown", "Unit", "Bool", "Number", "Text", "Null", "List", "Record", "Callable", "Result", "ForeignRef"}:
        raise ValueError(f"알 수 없는 타입: {spec}")
    return Type(spec, item=UNKNOWN if spec == "List" else None)


def compatible(actual, expected):
    if actual == NEVER:
        return True
    if "Unknown" in (actual.kind, expected.kind):
        return True
    if actual.kind == "Union":
        return all(compatible(t, expected) for t in actual.item)
    if expected.kind == "Union":
        return any(compatible(actual, t) for t in expected.item)
    if actual.kind == "Thing" and expected.kind == "Record":
        return all(k in ("kind", "id", "label") and compatible(TEXT, v) for k, v in expected.fields)
    if actual.kind != expected.kind:
        return False
    if expected.kind == "Thing":
        return not actual.item or not expected.item or set(actual.item) <= set(expected.item)
    if expected.kind in ("List", "Result"):
        return compatible(actual.item or UNKNOWN, expected.item or UNKNOWN)
    if expected.kind == "Record":
        if expected.observed:
            return True  # 관측 필드는 요구 사항이 아니다
        fields = dict(actual.fields)
        return all(k in fields and compatible(fields[k], v) for k, v in expected.fields)
    return True


def guard(value, spec, label):
    """Validate only the depth constrained by the declared contract."""
    expected = declared(spec)
    # Unknown has no value constraint. Bare containers constrain the outer
    # kind, so inferring every child just to discard its type is unnecessary.
    # Typed fields/elements and mismatches retain the complete check below.
    if expected.kind == 'Unknown':
        return value
    if expected.kind == 'Record' and isinstance(value, dict) and not expected.fields:
        return value
    if (expected.kind == 'List' and isinstance(value, list)
            and (expected.item is None or expected.item.kind == 'Unknown')):
        return value
    actual = infer(value)
    if not compatible(actual, expected):
        # 정적 검사(TYPE)와 같은 처방 — 값으로만 타입이 정해지는 입력은 실행에서 처음 드러난다.
        hint = (" 레코드 봉투의 행 목록은 .items로 꺼내 전달하세요." if expected.kind == "List" and actual.kind == "Record"
                else " 빈 값은 거짓이 아닙니다: re.search(패턴, $글) != null, len($목록) > 0처럼 물으세요." if expected.kind == "Bool"
                else " 없을 수 있는 값입니다: coalesce($값, 기본값)으로 채우거나 $값 != null 인지 먼저 물으세요." if actual.kind == "Null"
                else "")
        raise Fault("TYPE_CONTRACT", f"{label}: {expected}가 필요하지만 {actual}입니다.{hint}")
    return value


def describe_type(typ, budget=None):
    """Bounded structural contract view; never expose captured user values."""
    if budget is None:
        budget = [64]
    if budget[0] <= 0:
        return {'type': typ.kind, 'details_omitted': True}
    budget[0] -= 1
    result = {'type': typ.kind}
    if typ.kind == 'Thing' and typ.item:
        result['kinds'] = list(typ.item)
    if typ.roles is not None:
        result['roles'] = {r: list(k) if k else [] for r, k in typ.roles}
    if typ.kind == 'Unknown' and isinstance(typ.item, tuple) and typ.item[0] in ('parameter', 'application'):
        result.update(variable=typ.item[2], relation=typ.item[0])
        if len(typ.item) > 3 and typ.item[3]:
            result['path'] = list(typ.item[3])
    if typ.kind == 'Callable':
        if not typ.item:
            return {**result, 'contract': 'runtime', 'effects': ['unknown']}
        if typ.item[0] == 'requirement':
            _, params, returned, effects = typ.item
            result.update(params=[describe_type(t, budget) for t in params] if isinstance(params, tuple) else describe_type(params, budget),
                          result=describe_type(returned, budget), effects=list(effects), contract='required')
        elif typ.item[0] == 'builtin':
            from common.expression_ops import BUILTINS
            from common.expression_functions import CONTRACTS
            name = typ.item[1]
            low, high = BUILTINS.get(name, (0, 0))
            result.update(builtin=name, arity={'minimum': low, 'maximum': high}, effects=['pure'])
            if name in CONTRACTS:
                result.update(params=list(CONTRACTS[name][2]), result=CONTRACTS[name][3])
        elif typ.item[0] == 'lambda':
            result.update(params=list(typ.item[5]), definition_id=typ.item[1],
                          effects='input-dependent', result='input-dependent',
                          captures={k: describe_type(v, budget) for k, v in typ.item[2][:16]})
        elif typ.item[0] == 'action':
            _, key, params, required, receiver, effects, returned = typ.item
            result.update(definition_id=key, argument_style='named', required=list(required),
                          params={k: describe_type(v,budget) for k,v in params},
                          pipe_input=receiver, effects=list(effects), result=describe_type(returned,budget))
        elif typ.item[0] == 'function':
            result.update(definition_id=typ.item[1], argument_style='named', params=list(typ.item[3]),
                          required=list(typ.item[4]), pipe_input=next(iter(typ.item[3]),None),
                          effects='input-dependent', result='input-dependent')
    elif typ.kind == 'Union':
        result['alternatives'] = [describe_type(t, budget) for t in typ.item[:16]]
        if len(typ.item) > 16:
            result['alternatives_omitted'] = len(typ.item) - 16
    elif typ.kind == 'Record':
        result.update(fields={k: describe_type(v, budget) for k, v in typ.fields[:16]}, open=typ.open)
        if len(typ.fields) > 16:
            result['fields_omitted'] = len(typ.fields) - 16
    elif isinstance(typ.item, Type):
        result['item'] = describe_type(typ.item, budget)
    return result


def select_type(base, key, default=None):
    """Structural projection. None default means strict access, not JSON null.

    Return (selected type, may be absent). A known present null never selects
    the default. Finite alternatives retain every candidate's callable contract.
    """
    if isinstance(key, Type):
        choices = (key.literal,) if key.literal is not None else key.choices
        if choices is not None:
            result, missing = NEVER, False
            for choice in choices:
                value, absent = select_type(base, choice, default)
                result, missing = join(result, value), missing or absent
            return result, missing
        key = None
    if base == NEVER:
        return NEVER, False
    result, missing = NEVER, False
    for member in alternatives(base):
        if member.kind == 'Thing':
            member = Type('Record', tuple((k, TEXT) for k in ('kind', 'id', 'label')), open=False)
        if member.kind == 'Record':
            fields = dict(member.fields)
            if isinstance(key, str) and key in fields:
                value, absent = fields[key], False
            elif isinstance(key, str):
                value, absent = (UNKNOWN if member.open else NEVER), True
            elif type(key) is int and not member.open and fields.keys() == MATCH_FIELDS:
                value, absent = join(TEXT, NULL), False      # 정규식이 맞은 자리의 `$m[1]` = `$m.group(1)`
            else:
                value, absent = UNKNOWN if member.open else NEVER, True
                for field in fields.values():
                    value = join(value, field)
        elif member.kind == 'List':
            if type(key) is int and member.positions is not None:
                present = -len(member.positions) <= key < len(member.positions)
                value, absent = (member.positions[key] if present else NEVER), not present
            else:
                value, absent = member.item or UNKNOWN, True
        elif member.kind == 'Text':
            value, absent = TEXT, True
        else:
            value, absent = UNKNOWN, True
        if absent and default is not None:
            value = join(value, default)
        result, missing = join(result, value), missing or absent
    return (UNKNOWN if result == NEVER and default is None else result), missing
