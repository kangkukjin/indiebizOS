"""사물·명사값·한정 — 명사 언어의 값(2026-12-22 언어 개정, docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §3).

이 모듈은 아무것도 가져오지 않는다. 값 의미론·전송·표 연산이 모두 이 타입을 먼저 알아봐야 하기 때문이다.
둘 다 dict 의 하위 타입이라 표 동사·JSON·스크립트는 보통 Record 로 읽는다. 거꾸로 같은 모양의 사용자
Record 가 사물이 되는 길은 없다(타입으로만 판정한다).
"""

THING_FIELDS = ("kind", "id", "label")
# 명사값 봉투의 자기 칸 — 역할 이름으로 쓸 수 없다.
NOUN_FIELDS = ("items", "roles", "as_of", "source_complete")


def _frozen(self, *_args, **_kwargs):
    raise TypeError("사물은 바뀌지 않는 값입니다.")


class Thing(dict):
    """세계의 하나. 같음은 종류와 식별자로만 정한다 — 표시 이름은 비교하지 않는다."""
    __slots__ = ("_hash",)

    def __init__(self, kind, id, label=None):
        super().__init__(kind=kind, id=id, label=id if label is None else label)
        object.__setattr__(self, "_hash", hash((kind, id)))

    def __eq__(self, other):
        return self is other or (isinstance(other, Thing) and self._hash == other._hash
                                 and self["id"] == other["id"] and self["kind"] == other["kind"])

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return self._hash

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __reduce__(self):
        return Thing, (self["kind"], self["id"], self["label"])

    def __repr__(self):
        return f"{self['kind']}:{self['label']}"

    __setitem__ = __delitem__ = update = pop = popitem = clear = setdefault = __ior__ = _frozen


class NounValue(dict):
    """역할이 표시된 행 묶음. `items` 봉투이기도 하다.

    bare = `.역할` 로 고른 묶음(원소가 사물 자체). lineage 는 근거를 물을 때만 따라가는 실행 안의 계보이며
    전송되지 않는다.
    """
    __slots__ = ("noun", "bare", "lineage")

    def __init__(self, items, roles, *, noun="", bare=False, as_of="", complete=True, lineage=None, extra=None):
        super().__init__(items=items, roles={k: list(v) for k, v in roles.items()}, as_of=as_of,
                         source_complete=complete)
        for key, value in (extra or {}).items():
            if key not in NOUN_FIELDS:
                self[key] = value
        self.noun, self.bare, self.lineage = noun, bare, lineage

    @property
    def rows(self):
        return self["items"]

    @property
    def roles(self):
        return self["roles"]

    @property
    def complete(self):
        return self["source_complete"]

    @property
    def extra(self):
        return {k: v for k, v in self.items() if k not in NOUN_FIELDS}

    def with_rows(self, rows, *, roles=None, lineage=None, complete=None):
        return NounValue(rows, self.roles if roles is None else roles, noun=self.noun, bare=self.bare,
                         as_of=self["as_of"], complete=self.complete if complete is None else complete,
                         lineage=lineage, extra=self.extra)

    def __deepcopy__(self, memo):
        import copy
        return NounValue(copy.deepcopy(self.rows, memo), self.roles, noun=self.noun, bare=self.bare,
                         as_of=self["as_of"], complete=self.complete, lineage=self.lineage,
                         extra=copy.deepcopy(self.extra, memo))

    def __copy__(self):
        return self.with_rows(self.rows, lineage=self.lineage)

    def __reduce__(self):
        return _restore, (dict(self), self.noun, self.bare)


def _restore(fields, noun, bare):
    return NounValue(fields["items"], fields["roles"], noun=noun, bare=bare, as_of=fields["as_of"],
                     complete=fields["source_complete"], extra=fields)


class Quantifier:
    """역할 자리에서만 뜻이 있는 양 표시 — 값으로 저장하거나 전송하지 않는다."""
    __slots__ = ("mode", "count", "value")

    def __init__(self, mode, value, count=None):
        self.mode, self.value, self.count = mode, value, count

    def __deepcopy__(self, memo):
        import copy
        return Quantifier(self.mode, copy.deepcopy(self.value, memo), self.count)


def contains_noun(value):
    """전송 규약 3 이 필요한 값인가."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, (Thing, NounValue)):
            return True
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
        elif type(item).__name__ == "ResultValue":
            pending.extend((item.value, item.error))
    return False


def lower(value):
    """명사 규약을 모르는 소비자에게 보내는 형태 — 사물은 {kind,id,label}, 명사값은 보통 봉투 Record."""
    from common.expression_ir import ResultValue
    if isinstance(value, ResultValue):
        return ResultValue(value.ok, lower(value.value), lower(value.error), value.failure)
    if isinstance(value, dict):
        return {k: lower(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [lower(v) for v in value]
    return value
