"""Edition 2 core values, source locations and lossless boundary protocol.

Business records never double as execution envelopes. The codec tags *every*
container, so even a user record spelling a protocol tag remains ordinary data.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import json
import math
from common.foreign_ref import ForeignRef
from common.expression_things import Thing, NounValue, Quantifier


@dataclass(frozen=True)
class Unit:
    # 값 없음은 하나뿐이다 — 복사해도 같은 객체라야 `is UNIT` 판정(Fault.partial 등)이 복사 뒤에도 맞다.
    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


UNIT = Unit()


@dataclass(frozen=True)
class ResultValue:
    ok: bool
    value: object = UNIT
    error: object = None
    failure: object = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Node:
    kind: str
    start: int
    end: int
    data: dict = field(default_factory=dict)

    @property
    def id(self):
        return f"{self.kind}:{self.start}:{self.end}"


def parallel_branches(node):
    """Flatten parallel syntax, never values returned by a branch."""
    pending = [node]
    while pending:
        current = pending.pop()
        if current.kind == "parallel":
            pending.extend((current.data["right"], current.data["left"]))
        else:
            yield current


def record_fields(node):
    """Statically visible fields after ordered spreads; unknown overrides stay unknown.

    Never evaluate a value or callback during compilation. Field types from a
    reference are separately supplied by the compiler's structural environment.
    """
    if "entries" not in node.data:
        return node.data["fields"]
    def has_unknown_spread(record):
        return any(key is None and (value.kind != "record" or has_unknown_spread(value))
                   for key, value in record.data.get("entries", ()))
    fields = {}
    for key, value in node.data["entries"]:
        if key is not None:
            fields[key] = value
        elif value.kind == "record":
            if has_unknown_spread(value):
                fields = {k: Node("unknown", value.start, value.end) for k in fields}
            fields.update(record_fields(value))
        else:
            fields = {k: Node("unknown", value.start, value.end) for k in fields}
    return fields


class Fault(Exception):
    """Only catchable execution faults participate in catch/fallback."""
    def __init__(self, code, message, node=None, *, kind="runtime", partial=UNIT,
                 details=None):
        super().__init__(message)
        self.code, self.kind, self.node = code, kind, node
        self.partial, self.details = partial, details or {}
        self.frames = []
        self.evidence = []

    def __deepcopy__(self, memo):
        """예외의 기본 복사는 args(메시지 하나)로 생성자를 다시 불러 실패한다 — 상태를 그대로 옮긴다.

        on_error:"collect" 의 실패 Result 는 이 Fault 를 품는다. 그런 목록을 표 연산(take·filter)에 넘기면
        도구 경계의 인자 복사에서 "Fault.__init__() missing … 'message'" 로 죽었다(2026-12-05)."""
        import copy
        clone = type(self).__new__(type(self))
        Exception.__init__(clone, *self.args)
        memo[id(self)] = clone
        clone.__dict__.update(copy.deepcopy(self.__dict__, memo))
        return clone

    @property
    def catchable(self):
        return self.kind not in {"cancelled", "permission", "budget", "compile", "protocol", "suspended", "undecided"}

    def state(self):
        """실패가 아닌 멈춤의 상태 — 기다리는 중이거나, 부른 명사의 뜻이 아직 정해지지 않았다."""
        if self.kind == "suspended":
            return {"status": "suspended", "suspended": True, "waiting": self.details}
        return {"status": "undecided", "undecided": self.details} if self.kind == "undecided" else {}

    def view(self, source=""):
        out = {"code": self.code, "kind": self.kind, "message": str(self),
               "frames": self.frames, "has_partial": self.partial is not UNIT,
               "partial": self.partial if self.partial is not UNIT else None,
               "evidence": self.evidence, "details": self.details}
        if self.node:
            out["source_span"] = span(source, self.node)
        return out


def span(source, node):
    return {"source_hash": digest(source), "start": node.start, "end": node.end,
            "line": source.count("\n", 0, node.start) + 1,
            "column": node.start - source.rfind("\n", 0, node.start)}


def digest(value):
    if not isinstance(value, str):
        value = json.dumps(pack(value), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(value.encode()).hexdigest()


def pack(value, _path=()):
    from common.value_semantics import native_numeric_scalar
    value = native_numeric_scalar(value)
    if isinstance(value, ForeignRef):
        return ["foreign", value.fields()]
    if isinstance(value, Unit):
        return ["unit"]
    if isinstance(value, ResultValue):
        return ["result", value.ok, pack(value.value, (*_path, "value")), pack(value.error, (*_path, "error"))]
    if type(value) is int and abs(value) > 2**53 - 1:
        return ["integer", str(value)]
    if value is None or type(value) in (bool, str, int):
        return ["scalar", value]
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise Fault("NONFINITE", "유한한 숫자만 전송할 수 있습니다.", kind="protocol")
        return ["decimal", str(value)]
    if type(value) is float and math.isfinite(value):
        return ["scalar", value]
    if isinstance(value, (list, tuple)):
        return ["list", [pack(v, (*_path, i)) for i, v in enumerate(value)]]
    if isinstance(value, Thing):
        return ["thing", value["kind"], value["id"], value["label"]]
    if isinstance(value, NounValue):
        return ["noun", {"noun": value.noun, "bare": value.bare, "roles": value.roles,
                         "as_of": value["as_of"], "source_complete": value.complete},
                pack(value.rows, (*_path, "items")), pack(value.extra, _path)]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return ["record", [[k, pack(v, (*_path, k))] for k, v in value.items()]]
    if isinstance(value, Quantifier):
        raise Fault("QUANTIFIER_NEEDS_ROLE", f"{value.mode}은(는) 답이 아니라 명사의 역할 자리에 쓰는 조건입니다. "
                    f"[noun:이름]{{역할:{value.mode}(…)}}.다른역할 로 쓰세요.")
    raise Fault("VALUE_PROTOCOL", f"전송할 수 없는 실행 내부 값: {type(value).__name__}", kind="protocol",
                details={"path": list(_path), "value_type": type(value).__name__})


def unpack(value):
    try:
        tag = value[0]
        if tag == "foreign" and len(value) == 2 and isinstance(value[1], dict):
            fields = value[1]
            if set(fields) == set(ForeignRef.__dataclass_fields__) and all(type(v) is str and len(v) <= 512 for v in fields.values()):
                return ForeignRef(**fields)
        if tag == "unit" and len(value) == 1:
            return UNIT
        if tag == "scalar" and len(value) == 2:
            raw = value[1]
            if raw is None or type(raw) in (str, bool, int) or (type(raw) is float and math.isfinite(raw)):
                return raw
        if tag == "integer" and len(value) == 2 and isinstance(value[1], str):
            raw = int(value[1])
            if str(raw) == value[1]:
                return raw
        if tag == "decimal" and len(value) == 2 and isinstance(value[1], str):
            raw = Decimal(value[1])
            if raw.is_finite():
                return raw
        if tag == "list" and len(value) == 2:
            return [unpack(v) for v in value[1]]
        if tag == "record" and len(value) == 2:
            out = {}
            for key, v in value[1]:
                if not isinstance(key, str) or key in out:
                    raise ValueError("duplicate/non-text key")
                out[key] = unpack(v)
            return out
        if tag == "thing" and len(value) == 4 and all(isinstance(v, str) for v in value) and value[1] and value[2]:
            return Thing(value[1], value[2], value[3])
        if tag == "noun" and len(value) == 4 and set(value[1]) == {"noun", "bare", "roles", "as_of", "source_complete"}:
            head, items, extra = value[1], unpack(value[2]), unpack(value[3])
            roles = head["roles"]
            if (type(head["bare"]) is bool and type(head["source_complete"]) is bool and isinstance(items, list)
                    and isinstance(extra, dict) and isinstance(head["as_of"], str) and isinstance(head["noun"], str)
                    and all(isinstance(r, str) and isinstance(ks, list) and all(isinstance(k, str) for k in ks)
                            for r, ks in roles.items())):
                return NounValue(items, roles, noun=head["noun"], bare=head["bare"], as_of=head["as_of"],
                                 complete=head["source_complete"], extra=extra)
        if tag == "result" and len(value) == 4 and type(value[1]) is bool:
            return ResultValue(value[1], unpack(value[2]), unpack(value[3]))
    except (ValueError, TypeError, IndexError, KeyError):
        pass
    raise Fault("VALUE_PROTOCOL", "올바른 ibl-value/1 값이 아닙니다.", kind="protocol")


def projection(value):
    """Human-readable view. `value_wire` is the authoritative typed value."""
    from common.expression_ops import Builtin, Closure, CallableRef
    if isinstance(value, (Builtin, Closure, CallableRef)):
        definition = (value.name if isinstance(value, Builtin) else value.body.id if isinstance(value, Closure)
                      else value.symbol or value.node + ':' + value.action)
        return {'$ibl': 'callable', 'definition': definition, 'transportable': False}
    from common.value_semantics import native_numeric_scalar
    value = native_numeric_scalar(value)
    if isinstance(value, ForeignRef):
        return value.view()
    if isinstance(value, Unit):
        return {"$ibl": "unit"}
    if isinstance(value, ResultValue):
        return {"$ibl": "result", "ok": value.ok, "value": projection(value.value),
                "error": projection(value.error)}
    if isinstance(value, Decimal):
        from common.value_semantics import decimal_json_number
        try:
            return decimal_json_number(value)
        except ValueError:
            return {"$ibl": "decimal", "text": str(value)}
    if type(value) is int and abs(value) > 2**53 - 1:
        return {"$ibl": "integer", "text": str(value)}
    if isinstance(value, (list, tuple)):
        return [projection(v) for v in value]
    if isinstance(value, Thing):
        return {"$ibl": "thing", **value}
    if isinstance(value, dict):
        return {k: projection(v) for k, v in value.items()}
    return value
