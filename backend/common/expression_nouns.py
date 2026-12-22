"""명사 대수 — 역할 투영·결합·한정·집합·근거(설계 §3.3~3.7).

여기에는 효과도 이름도 없다. 어떤 명사가 있고 무엇을 읽는지는 정의(자료)가 말하고, 원천을 읽는 일은
호출자가 넘기는 `fetch` 가 한다. 역할은 방향이 없다 — 어느 역할로 거르고 어느 역할을 고르든 같은 규칙이다.
"""
from common.expression_ir import Fault
from common.expression_things import NOUN_FIELDS, NounValue, Quantifier, Thing

QUANTIFIERS = ("every", "atleast", "none", "through")
NOUN_CALLS = ("thing", *QUANTIFIERS, "why")
SET_CALLS = ("union", "intersection", "difference")
WHY_LIMIT = 64          # 한 사물에 대해 싣는 근거 묶음 수의 상한


def kind_text(kinds):
    return "|".join(kinds) if kinds else "종류 미상"


def role_text(roles):
    return ", ".join(f"{role}:{kind_text(kinds)}" for role, kinds in roles.items()) or "없음"


# ── 사물 ─────────────────────────────────────────────────────────────────────
def spell(kind, ident):
    """종류가 정한 표기. 어떤 종류가 어떤 표기인지는 어휘의 선언(`form`)이라 여기서는 모른다 — 명사 실행층이 채운다."""
    return ident


def make_thing(kind, ident, label=None):
    import unicodedata
    from common.expression_ops import scalar_text
    if not isinstance(kind, str) or not kind.strip() or "|" in kind:
        raise Fault("KIND", 'thing의 첫 인자는 종류 이름입니다. 예: thing("논문", 식별자, 제목).')
    if ident is None or ident == "":
        return None     # 식별자가 없으면 사물이 아니다. 이름·제목으로 대신 만들지 않는다.
    if isinstance(ident, bool) or isinstance(ident, (dict, list)):
        raise Fault("KIND", "thing의 식별자는 Text 또는 Number입니다.")
    ident = unicodedata.normalize("NFC", scalar_text(ident)).strip()
    if not ident:
        return None
    if label is not None and label != "":
        label = scalar_text(label)
    kind = unicodedata.normalize("NFC", kind.strip())
    ident = spell(kind, ident)
    return Thing(kind, ident, label or ident)


# ── 묶음으로 읽기 ─────────────────────────────────────────────────────────────
class Members:
    """역할 자리·집합 연산에 들어온 값을 중복 없는 사물 묶음으로 읽은 것."""
    __slots__ = ("things", "complete", "source", "left")

    def __init__(self, things, complete, source, left=None):
        self.things, self.complete, self.source = things, complete, source
        self.left = left or {}      # 종류가 맞지 않아 뺀 것 {종류: 수}

    def settle(self, same):
        """원천을 읽고서야 알게 된 표기를 입힌다. things 는 제자리에서 고친다 — 이어 가는 계산이 같은 묶음을 쥐고 있다."""
        fresh = {canonical(t, same): None for t in self.things}
        if fresh.keys() != self.things.keys():
            self.things.clear()
            self.things.update(fresh)
            self.source = canonical(self.source, same)

    def value(self, role, kinds):
        """명사 본문이 받는 모양 — 역할 하나짜리 묶음."""
        source = self.source
        if isinstance(source, NounValue) and source.bare and list(source.roles) == [role]:
            return source
        return NounValue(list(self.things), {role: kinds or ()}, bare=True, complete=self.complete,
                         as_of=source["as_of"] if isinstance(source, NounValue) else "",
                         lineage=("rename", source))


def pick_role(value, kinds=None, where=""):
    """여러 역할 중 종류가 맞는 유일한 역할."""
    roles = value.roles
    names = [r for r, own in roles.items() if not kinds or not own or set(own) & set(kinds)]
    if len(names) == 1:
        return names[0]
    if not names:
        if not value.rows and not roles:
            return None
        raise Fault("KIND", f"{where}{kind_text(kinds)} 자리에 [{role_text(roles)}] 를 넣을 수 없습니다.",
                    details={"expected": list(kinds or ()), "roles": roles})
    raise Fault("ROLE_AMBIGUOUS", f"{where}어느 역할인지 정해지지 않습니다. 뒤에 .역할 을 붙이세요: "
                + ", ".join("." + n for n in names), details={"roles": names})


def members(value, kinds=None, where="", *, partial=False):
    """partial = 종류가 섞였으면 맞는 것만 쓴다. 덜 찾을 뿐 거짓이 생기지 않는 자리에서만 켠다."""
    complete, found, pending = True, {}, [value]
    while pending:
        item = pending.pop(0) if len(pending) < 64 else pending.pop()
        if isinstance(item, Thing):
            found.setdefault(item)
        elif isinstance(item, NounValue):
            complete = complete and item.complete
            if not item.bare:
                role = pick_role(item, kinds, where)
                item = project(item, role) if role else item
            found.update(dict.fromkeys(item.rows))
        elif isinstance(item, (list, tuple)):
            for member in item:
                if isinstance(member, Thing):
                    found.setdefault(member)
                elif member is not None:
                    pending.append(member)
        elif isinstance(item, dict) and isinstance(item.get("items"), list):
            pending.append(item["items"])
        else:
            shown = kind_text(kinds) if kinds else "종류"
            raise Fault("KIND", f"{where}사물이나 명사값이 필요합니다. 글자·숫자는 thing(\"{shown}\", 식별자)로 만들고, "
                                "행 목록은 사물이 든 칸을 고르세요.", details={"actual": _shape(item)})
    if kinds:
        left = {}
        for thing in found:
            if thing["kind"] not in kinds:
                left[thing["kind"]] = left.get(thing["kind"], 0) + 1
        fit = len(found) - sum(left.values())
        if left and not fit:
            raise Fault("KIND", f"{where}{kind_text(kinds)} 자리에 {kind_text(sorted(left))}을(를) 넣을 수 없습니다.",
                        details={"expected": list(kinds), "actual": sorted(left)})
        if left and not partial:
            only = " or ".join(f'$t.kind == "{k}"' for k in kinds)
            raise Fault("KIND", f"{where}{kind_text(kinds)} {fit}개에 " + ", ".join(f"{k} {n}개" for k, n in sorted(left.items()))
                        + "가 섞여 있습니다. 여기서 일부를 빼면 답이 틀릴 수 있어 멈췄습니다. "
                        f"{kind_text(kinds)}만 묻는 것이면 먼저 filter(묶음.items, ($t)=>{only}) 로 좁히세요.",
                        details={"expected": list(kinds), "fit": fit, "left_out": left})
        if left:
            found = {t: None for t in found if t["kind"] in kinds}
            if isinstance(value, NounValue) and value.bare:
                value = value.with_rows(list(found), complete=False, lineage=("rename", value))
            return Members(found, False, value, left)
    return Members(found, complete, value)


def _shape(value):
    from common.expression_ops import diagnostic_type
    return diagnostic_type(value)


def project(value, role):
    """`.역할` — 중복 없는 사물 묶음."""
    roles = value.roles
    if role not in roles:
        if not roles and not value.rows:
            return value
        row = next((r for r in value.rows if isinstance(r, dict) and role in r), None)
        hint = f" {role}은(는) 역할이 아니라 행의 값입니다 — map(값.items, ($r)=>$r.{role})로 읽으세요." if row is not None else ""
        raise Fault("UNKNOWN_ROLE", f"역할이 없습니다: {role}. 있는 역할: {role_text(roles)}.{hint}",
                    details={"roles": list(roles)})
    if value.bare:
        return value
    found = {}
    for row in value.rows:
        thing = row.get(role)
        if thing is not None:
            found.setdefault(thing)
    return NounValue(list(found), {role: roles[role]}, noun=value.noun, bare=True, as_of=value["as_of"],
                     complete=value.complete, lineage=("project", value, role))


# ── 결합과 한정 ───────────────────────────────────────────────────────────────
def select(fetch, roles, given, quants, out, *, noun="", needs=(), tick=lambda: None):
    """조건에 맞는 행. fetch(pushed) 는 본문을 계산한 명사값을 돌려준다 — 조건을 무시해도 여기서 다시 거른다."""
    complete = all(m.complete for m in given.values())
    if any(not m.things for m in given.values()):
        return NounValue([], roles, noun=noun, complete=complete, lineage=("base",))
    for role, (mode, count, group) in quants.items():
        if mode == "every" and not group.things:
            raise Fault("EMPTY_EVERY", f"{noun}.{role}: 빈 묶음에 대한 \"모두\"입니다. 앞 단계가 0건인지 확인하세요.",
                        details={"role": role, "count": 0, "source_complete": group.complete})
    if not quants:
        base = _fetch(fetch, given, needs, noun, roles)
        if not given:
            return base
        return base.with_rows(_matching(base.rows, given, tick), complete=base.complete and complete,
                              lineage=("restrict", base, given))
    if any(mode == "through" for mode, _, _ in quants.values()):
        return _through(fetch, roles, given, quants, out, noun, needs, complete, tick)
    # 한정이 둘 이상이면 한 한정의 조건으로 원천을 줄일 수 없다 — 다른 한정이 봐야 할 행이 사라진다.
    pushed = dict(given)
    if len(quants) == 1:
        (role, (mode, _, group)), = quants.items()
        if mode != "none":
            pushed[role] = group
    base = _fetch(fetch, pushed, needs, noun, roles)
    hits, seen, unknown = {}, {}, set()
    for row in _matching(base.rows, given, tick):
        thing = row.get(out)
        if thing is None:
            continue
        seen.setdefault(thing, []).append(row)
        for role, (mode, _, group) in quants.items():
            other = row.get(role)
            if other is None:
                if mode == "none":
                    unknown.add(thing)
            elif other in group.things:
                hits.setdefault((thing, role), set()).add(other)
    for role, (mode, _, group) in quants.items():
        complete = complete and group.complete
        if mode == "none" and not (base.complete and group.complete):
            raise Fault("INCOMPLETE_NONE", f"{noun}.{role}: 원천을 끝까지 읽지 않았거나 물은 대상을 원천이 알아보지 못해 \"없음\"을 판정할 수 없습니다.",
                        details={"role": role, "source_complete": base.complete, "group_complete": group.complete})

    def holds(thing):
        for role, (mode, count, group) in quants.items():
            n = len(hits.get((thing, role), ()))
            if not (n == len(group.things) if mode == "every" else n >= count if mode == "atleast" else n == 0):
                return False
        return True

    chosen = [t for t in seen if holds(t)]
    unsure = [t for t in chosen if t in unknown]
    if unsure:
        raise Fault("INCOMPLETE_NONE", f"{noun}: 식별되지 않은 상대가 있어 \"없음\"을 판정할 수 없는 {out}이(가) "
                    f"{len(unsure)}건 있습니다.", details={"unidentified": len(unsure)})
    positive = {role: group for role, (mode, _, group) in quants.items() if mode != "none"}
    rows = [row for t in chosen for row in seen[t]
            if not positive or any(row.get(r) in g.things for r, g in positive.items())]
    return base.with_rows(rows, complete=base.complete and complete,
                          lineage=("quant", base, given, positive, out))


def _fetch(fetch, pushed, needs, noun, roles):
    if needs and not any(role in pushed for role in needs):
        raise Fault("NEEDS_ROLE", f"{noun}은(는) 전부 셀 수 없습니다. {'·'.join(needs)} 중 하나를 정하세요.",
                    details={"needs": list(needs), "roles": list(roles)})
    return fetch(pushed)


def _matching(rows, given, tick):
    if not given:
        return rows
    checks = [(role, group.things) for role, group in given.items()]
    out = []
    for index, row in enumerate(rows):
        if not index % 256:
            tick()
        if all(row.get(role) in things for role, things in checks):
            out.append(row)
    return out


def _through(fetch, roles, given, quants, out, noun, needs, complete, tick):
    if len(quants) != 1:
        raise Fault("QUANTIFIER_MIX", "through는 다른 한정과 함께 쓸 수 없습니다. 먼저 이어 간 묶음을 변수에 받고 "
                                      "intersection·difference로 거르세요.")
    (role, (_, _, start)), = quants.items()
    a, b = roles.get(role), roles.get(out)
    if a and b and not set(a) & set(b):
        raise Fault("KIND", f"{noun}: through는 종류가 같은 두 역할 사이에서만 되풀이합니다. "
                            f"{role}:{kind_text(a)} · {out}:{kind_text(b)}")
    complete = complete and start.complete
    whole, base = None, None
    if not needs:
        whole = fetch(dict(given))
        if whole.complete:      # 전부 읽었으면 단계마다 다시 부르지 않는다.
            index = {}
            for row in _matching(whole.rows, given, tick):
                index.setdefault(row.get(role), []).append(row)
        else:
            whole = None
    frontier, reached, rows, via = dict(start.things), {}, [], {}
    while frontier:
        tick()
        if whole is not None:
            base, step = whole, [row for thing in frontier for row in index.get(thing, ())]
        else:
            base = fetch({**given, role: Members(frontier, start.complete, list(frontier))})
            complete = complete and base.complete
            step = [row for row in _matching(base.rows, given, tick) if row.get(role) in frontier]
        following = {}
        for row in step:
            thing = row.get(out)
            if thing is None:
                continue
            if thing not in reached:
                following.setdefault(thing)
                rows.append(row)
                via.setdefault(thing, []).append(row)
        reached.update(following)
        frontier = following
    if base is None:
        return NounValue([], roles, noun=noun, complete=complete, lineage=("base",))
    return base.with_rows(rows, complete=complete, lineage=("through", noun, role, start, via))


# ── 집합 ─────────────────────────────────────────────────────────────────────
def set_call(name, args):
    head = next(a for a in args if isinstance(a, NounValue))
    if head.bare:
        role = next(iter(head.roles), None)
    else:
        role = pick_role(head, None, f"{name}: ")
    groups = [members(a, None, f"{name}: ") for a in args]
    known = [{t["kind"] for t in g.things} for g in groups if g.things]
    for i, kinds in enumerate(known[1:], 1):
        if not kinds & known[0]:
            raise Fault("KIND", f"{name}: {kind_text(sorted(known[0]))}과(와) {kind_text(sorted(kinds))}은(는) "
                                "종류가 달라 함께 셀 수 없습니다.")
    first, rest = groups[0], groups[1:]
    if name == "difference" and not rest[0].complete:
        raise Fault("INCOMPLETE_NONE", "difference: 빼는 묶음을 끝까지 읽지 않았거나, 원천이 알아보지 못했거나 종류가 달라 뺀 대상이 있어 \"없음\"을 판정할 수 없습니다.",
                    details={"source_complete": False})
    if name == "union":
        chosen = {}
        for group in groups:
            chosen.update(dict.fromkeys(group.things))
    elif name == "intersection":
        chosen = [t for t in first.things if t in rest[0].things]
    else:
        chosen = [t for t in first.things if t not in rest[0].things]
    times = [a["as_of"] for a in args if isinstance(a, NounValue) and a["as_of"]]
    role = role or next((r for a in args if isinstance(a, NounValue) for r in a.roles), None)
    kinds = {}
    for a in args:
        if isinstance(a, NounValue):
            for own in a.roles.values():
                kinds.update(dict.fromkeys(own if a.bare else ()))
    kinds.update(dict.fromkeys(t["kind"] for t in chosen))
    return NounValue(list(chosen), {role: list(kinds)} if role else {}, noun=head.noun, bare=True,
                     as_of=min(times, default=""), complete=all(g.complete for g in groups),
                     lineage=("set", name, groups))


# ── 표 동사를 지난 뒤 ──────────────────────────────────────────────────────────
def retain(source, result, *others):
    """명사값을 받은 표 동사의 결과에서 역할이 남은 만큼을 명사값으로 되돌린다. 여럿을 합쳤으면 역할도 합친다."""
    sources = (source, *others)
    rows = result.get("items") if isinstance(result, dict) else result
    if isinstance(result, NounValue) or not isinstance(rows, list):
        return result
    extra = {k: v for k, v in result.items() if k not in NOUN_FIELDS} if isinstance(result, dict) else {}
    if source.bare:
        if not all(isinstance(row, Thing) for row in rows) or any(o.roles != source.roles for o in others):
            return result
        roles = source.roles
    else:
        merged = {}
        for one in sources:
            for role, kinds in ({} if one.bare else one.roles).items():
                merged[role] = list(dict.fromkeys([*merged.get(role, ()), *kinds]))
        roles = {role: kinds for role, kinds in merged.items()
                 if all(isinstance(row, dict) and role in row and (row[role] is None or isinstance(row[role], Thing))
                        for row in rows)}
        if not roles:
            return result
    return NounValue(rows, roles, noun=source.noun, bare=source.bare, as_of=source["as_of"],
                     complete=all(s.complete for s in sources), lineage=("rows", *sources), extra=extra)


# 행을 옮기기만 하는 도구는 {kind,id,label} 레코드를 돌려준다. 넣은 사물이면 그 사물로 되돌린다.
def _things(value, found):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, Thing):
            kept = found.setdefault((item["kind"], item["id"]), item)
            if kept["label"] == kept["id"] != item["label"]:
                found[item["kind"], item["id"]] = item
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return found


def _replace(value, found, given):
    """given=True: 같은 사물에 표시 이름을 하나로 맞춘다(안 맞추면 한 사물이 두 묶음으로 갈린다)."""
    if isinstance(value, Thing):
        return found.get((value["kind"], value["id"]), value) if given else value
    if isinstance(value, NounValue):
        out = value.with_rows(_replace(value.rows, found, given)) if given else value
        return out
    if isinstance(value, dict):
        if not given and value.keys() == {"kind", "id", "label"}:
            thing = found.get((value["kind"], value["id"])) if isinstance(value["id"], str) else None
            if thing is not None and thing["label"] == value["label"]:
                return thing
        return {k: _replace(v, found, given) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_replace(v, found, given) for v in value]
    return value


def carried(args, invoke):
    """사물이 든 표를 도구에 맡기고 돌려받는다."""
    found = _things(args, {})
    return _replace(invoke(_replace(args, found, True)), found, False) if found else invoke(args)


# ── 같은 것 ───────────────────────────────────────────────────────────────────
def canonical(value, same):
    """확인된 같음을 입힌다 — 한 무리의 사물은 대표 식별자 하나가 된다. same: {(종류, 식별자): (대표, 전원)}."""
    if not same:
        return value
    if isinstance(value, Thing):
        found = same.get((value["kind"], value["id"]))
        return value if found is None or found[0] == value["id"] else Thing(value["kind"], found[0], value["label"])
    if isinstance(value, NounValue):
        rows, origins = [], {}
        for row in value.rows:
            new = canonical(row, same)
            if new is not row:
                origins[id(new)] = row
            rows.append(new)
        if not origins:
            return value
        return value.with_rows(list(dict.fromkeys(rows)) if value.bare else rows, lineage=("same", value, same, origins))
    if isinstance(value, dict):
        out = {k: canonical(v, same) for k, v in value.items()}
        return out if any(out[k] is not value[k] for k in out) else value
    if isinstance(value, (list, tuple)):
        out = [canonical(v, same) for v in value]
        return out if any(a is not b for a, b in zip(out, value)) else value
    return value


class Apart:
    """한 번호를 함께 쓰는 다른 것들(원장의 apart). 행에 함께 나온 사물을 보고 가른다.

    대상은 대표로 맞춰 견준다 — 어느 식별자로 말했든 같다. 가르기가 먼저고 같음(canonical)이 다음이다.
    """

    def __init__(self, records, same):
        self.same, self.rules, self.base = same, {}, {}
        for r in records:
            self.rules.setdefault((r["kind"], self.rep(r["kind"], r["id"])), {})[r["in_kind"], self.rep(r["in_kind"], r["in_id"])] = r["other"]
            self.base[r["kind"], r["other"]] = r["id"]

    def rep(self, kind, ident):
        return self.same.get((kind, ident), (ident,))[0]

    def root(self, thing):
        """원천이 아는 원래 번호."""
        ident = thing["id"]
        while (thing["kind"], ident) in self.base:
            ident = self.base[thing["kind"], ident]
        return thing if ident == thing["id"] else Thing(thing["kind"], ident, thing["label"])

    def _other(self, thing, name, cells):
        ident, seen = thing["id"], set()
        while (cell := (thing["kind"], self.rep(thing["kind"], ident))) in self.rules and cell not in seen:
            seen.add(cell)
            found = {self.rep(thing["kind"], o): o for key, c in cells.items() if key != name and (o := self.rules[cell].get(c))}
            if len(found) > 1:
                raise Fault("APART_CONFLICT", f"{thing['label']}({ident})을(를) 이 행이 서로 다른 둘로 가리킵니다: {', '.join(sorted(found.values()))}. "
                                              "둘이 같으면 [self:workflow]{op:\"same\"}로 잇고, 아니면 잘못 가른 쪽을 undo:true로 되돌리세요.")
            if not found:
                break
            ident = next(iter(found.values()))
        return ident

    def row(self, row):
        if not self.rules or not isinstance(row, dict) or isinstance(row, Thing):
            return row
        cells, out = {k: (v["kind"], self.rep(v["kind"], v["id"])) for k, v in row.items() if isinstance(v, Thing)}, None
        for name, cell in cells.items():
            if cell in self.rules and (other := self._other(row[name], name, cells)) != row[name]["id"]:
                out = out or dict(row)
                out[name] = Thing(cell[0], other, row[name]["label"])
        return out or row

    def value(self, value):
        """명사의 답을 가른다. 근거는 원천이 준 행을 가리킨다."""
        if not self.rules or not isinstance(value, NounValue) or value.bare:
            return value
        rows, origins = [], {}
        for row in value.rows:
            new = self.row(row)
            if new is not row:
                origins[id(new)] = row
            rows.append(new)
        return value.with_rows(rows, lineage=("same", value, {}, origins)) if origins else value

    def asked(self, value):
        """본문에 물을 때 — 무리 전원과 원래 번호까지 넘긴다. 돌아온 답은 가른 뒤 역할로 다시 걸러진다."""
        value = expanded(value, self.same)
        extra = [t for one in value.rows if (t := self.root(one)) is not one] if self.base else []
        if not extra:
            return value
        return expanded(value.with_rows(list(dict.fromkeys([*value.rows, *extra])), lineage=("same", value, {}, {})), self.same)


def expanded(value, same):
    """원천에 물을 때는 무리 전원의 식별자로 묻는다 — 대표만 물으면 다른 식별자로 적힌 행을 놓친다."""
    if not same or not any((t["kind"], t["id"]) in same for t in value.rows):
        return value
    rows = []
    for thing in value.rows:
        found = same.get((thing["kind"], thing["id"]))
        rows += [thing] if found is None else [t if (t := Thing(thing["kind"], one, thing["label"])) != thing else thing
                                               for one in found[1]]
    return value.with_rows(list(dict.fromkeys(rows)), lineage=("same", value, same, {}))


# ── 근거 ─────────────────────────────────────────────────────────────────────
class _Why:
    """근거는 물을 때만, 실행 안에 남은 계보를 거꾸로 따라 계산한다. 원천을 다시 읽지 않는다."""

    def __init__(self, tick):
        self.tick, self.rows, self.memo = tick, {}, {}

    def cap(self, supports):
        return set(sorted(supports, key=lambda s: (len(s), sorted(self.rows[i][2] for i in s)))[:WHY_LIMIT])

    def product(self, left, right):
        return self.cap({a | b for a in left for b in right})

    def leaf(self, noun, row):
        self.rows.setdefault(id(row), (noun, row, len(self.rows)))
        return {frozenset((id(row),))}

    def group(self, group, thing):
        source = group.source
        return self.thing(source, thing)

    def thing(self, value, thing):
        self.tick()
        if not isinstance(value, NounValue):
            if isinstance(value, dict) and not isinstance(value, Thing):
                value = value.get("items")
            if isinstance(value, (list, tuple)):
                out = set()
                for item in value:
                    if isinstance(item, (NounValue, list, tuple)) and thing in members(item).things:
                        out |= self.thing(item, thing)
                    elif item == thing:
                        out.add(frozenset())
                return self.cap(out)
            return {frozenset()}
        key = id(value), thing
        if key in self.memo:
            return self.memo[key]
        self.memo[key] = set()
        lineage = value.lineage or ("given",)
        op, result = lineage[0], set()
        if op == "project":
            result = self.projected(lineage[1], lineage[2], thing)
        elif op == "rename" or op == "rows" and value.bare:
            for source in lineage[1:] if op == "rows" else lineage[1:2]:
                if op == "rename" or thing in source.rows:
                    result |= self.thing(source, thing)
        elif op == "same" and value.bare:
            for one in lineage[1].rows:
                if canonical(one, lineage[2]) == canonical(thing, lineage[2]):
                    result |= self.thing(lineage[1], one)
        elif op == "supposed" and value.bare:
            before = lineage[1]
            result = self.thing(before, thing) if before.bare and thing in before.rows else self.leaf(value.noun, thing)
        elif op == "set":
            _, name, groups = lineage
            if name == "union":
                for group in groups:
                    if thing in group.things:
                        result |= self.group(group, thing)
            elif name == "intersection":
                result = self.product(self.group(groups[0], thing), self.group(groups[1], thing))
            else:
                result = self.group(groups[0], thing)
        elif value.bare:
            result = self.leaf(value.noun, thing) if op == "base" else {frozenset()}
        else:
            role = next((r for r in value.roles if any(row.get(r) == thing for row in value.rows)), None)
            result = self.projected(value, role, thing) if role else set()
        self.memo[key] = result = self.cap(result)
        return result

    def projected(self, parent, role, thing):
        lineage = parent.lineage or ("given",)
        rows = [row for row in parent.rows if isinstance(row, dict) and row.get(role) == thing]
        if lineage[0] == "through":
            return self.chain(lineage, thing, set())
        if lineage[0] == "quant" and lineage[3]:
            # "모두·n개 이상"의 근거는 갈래가 아니라 한 묶음이다 — 한 행만으로는 답이 되지 않는다.
            _, base, given, positive, _ = lineage
            together = frozenset()
            for row in rows:
                options = self.restricted(base, given, row)
                for other, group in positive.items():
                    if row.get(other) in group.things:
                        options = self.product(options, self.group(group, row[other]))
                if options:
                    together |= min(options, key=len)
            return {together}
        out = set()
        for row in rows:
            out |= self.row(parent, row)
        return out

    def chain(self, lineage, thing, visiting):
        _, noun, role, start, via = lineage
        out = set()
        for row in via.get(thing, ()):
            before = row[role]
            if before in start.things:
                previous = self.group(start, before)
            elif before in visiting:
                continue
            else:
                previous = self.chain(lineage, before, visiting | {thing})
            out |= self.product(self.leaf(noun, row), previous)
        return self.cap(out)

    def restricted(self, base, given, row):
        result = self.row(base, row)
        for role, group in given.items():
            result = self.product(result, self.group(group, row[role]))
        return result

    def row(self, value, row):
        self.tick()
        lineage = value.lineage or ("given",)
        op = lineage[0]
        if op == "supposed":
            before = lineage[1]
            return self.row(before, row) if any(r is row for r in before.rows) else self.leaf(value.noun, row)
        if op == "same":
            return self.row(lineage[1], lineage[3].get(id(row), row))
        if op in ("restrict", "quant"):
            return self.restricted(lineage[1], lineage[2], row)
        if op == "rows":
            wanted = {k for k in value.roles if row.get(k) is not None}
            whole, partial = set(), None
            for source in lineage[1:]:
                shared = wanted & source.roles.keys()
                same = [r for r in source.rows if shared and all(r.get(k) == row.get(k) for k in shared)]
                close = [r for r in same if all(r[k] == row[k] for k in r.keys() & row.keys())]
                found = set()
                for origin in close or same:
                    found |= self.row(source, origin)
                if not found:
                    continue
                if shared == wanted:
                    whole |= found          # 이 원천만으로 이 행이 선다 — 다른 원천은 또 하나의 갈래다.
                else:                       # join — 두 원천의 행이 함께 있어야 선다.
                    partial = found if partial is None else self.product(partial, found)
            return self.cap(whole or partial or set())
        return self.leaf(value.noun, row)


def why(value, thing, tick=lambda: None):
    """그 사물이 답에 든 까닭 — 원천 행 묶음의 목록. 답에 없으면 빈 목록이다."""
    if not isinstance(thing, Thing):
        raise Fault("KIND", "why의 두 번째 인자는 그 답에 든 사물입니다. 예: why($답, $답.items[0]).")
    if not isinstance(value, NounValue):
        raise Fault("KIND", "why의 첫 인자는 명사값입니다.")
    if value.lineage is None:
        raise Fault("NO_LINEAGE", "이 명사값은 다른 실행에서 온 저장본이라 근거를 되짚을 수 없습니다. "
                                  "같은 프로그램 안에서 명사를 부르고 바로 물으세요.")
    if value.bare:
        inside = thing in value.rows
    else:
        inside = any(row.get(role) == thing for row in value.rows for role in value.roles)
    if not inside:
        return []
    trace = _Why(tick)
    supports = sorted(trace.thing(value, thing), key=lambda s: (len(s), sorted(trace.rows[i][2] for i in s)))
    return [[{"noun": noun, "row": row} for noun, row, _ in sorted((trace.rows[i] for i in support), key=lambda e: e[2])]
            for support in supports]


# ── 내장 함수 입구 ────────────────────────────────────────────────────────────
def call(name, args, tick):
    if name == "thing":
        return make_thing(*args)
    if name == "why":
        return why(args[0], args[1], tick)
    if name == "atleast":
        count, value = args
        if type(count) is not int or count < 1:
            raise Fault("INTEGER_REQUIRED", "atleast의 첫 인자는 1 이상의 정수입니다: atleast(3, $묶음).")
        return Quantifier(name, value, count)
    return Quantifier(name, args[0])


def list_view(value):
    """목록을 받는 내장 함수에 들어온 명사값은 그 행이다."""
    return value.rows if isinstance(value, NounValue) else value
