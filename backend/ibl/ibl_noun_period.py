"""기간 — 모든 명사가 함께 지키는 약속(docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md §13).

행에 `날짜` 열이 있으면 그 명사는 `부터`(그날을 넣음)·`까지`(그날을 뺌)로 물을 수 있다. 거르는 일은 언제나 여기서
한다. 정의가 같은 이름의 인자를 선언하는 것은 원천에서 덜 읽기 위해서이고, 정확히 거르지 않아도 답은 같다. 그래서 두
이름은 어느 명사에서나 기간이고 다른 뜻으로 쓰지 않는다.
날짜를 모르는 행은 기간 안인지 알 수 없으므로 빼되, 뺐다고 말하고 답을 완전하지 않다고 표시한다.
"""
import re

from common.expression_things import Thing
from ibl_v2_ir import Fault
from ibl_v2_types import TEXT, alternatives

SINCE, UNTIL, DAY = '부터', '까지', '날짜'
PERIOD = (SINCE, UNTIL)
OPEN = (None, '', '9999')
_BOUND = re.compile(r'\d{4}(-\d\d(-\d\d)?)?')
_DAY = re.compile(r'\d{4}-\d\d-\d\d')
HOW = f'행에 {DAY} 열(예: "2026-12-01")을 두면 어느 명사든 {SINCE}·{UNTIL}로 물을 수 있습니다.'


def implied(name, params):
    """정의가 적지 않아도 받는 기간 인자인가."""
    return name in PERIOD and name not in params


def check(compiler, node, noun, asked, given, typ):
    """선언하지 않은 기간 인자의 형과, 그 명사의 행에 때가 있는지. 열을 모르면 실행이 본다."""
    for name in asked:
        if any(m.kind not in ('Null', 'Unknown', 'Text') for m in alternatives(given[name])):
            compiler.need(node, given[name], TEXT)
    if not asked:
        return
    rows = [dict(m.fields).get('items') for m in alternatives(typ) if m.kind == 'Record' and m.roles is not None]
    items = [r.item for r in rows if r is not None and r.item is not None]
    if items and all(i.kind == 'Thing' or i.kind == 'Record' and not i.open and DAY not in dict(i.fields) for i in items):
        compiler.issue(node, 'NO_DATE', f"{noun}의 행에는 {DAY}가 없어 {'·'.join(asked)}로 거를 수 없습니다. {HOW}")


def within(runtime, node, noun, value, bounds, own=()):
    """답에서 기간 안의 행만. bounds = {부터|까지: 값}, own = 정의가 선언해 본문도 받은 것."""
    dated = [isinstance(r, dict) and not isinstance(r, Thing) and DAY in r for r in value.rows]
    for name, bound in bounds.items():
        if bound not in OPEN and not (isinstance(bound, str) and _BOUND.fullmatch(bound)):
            raise Fault('PERIOD', f'{noun}.{name}은(는) 날짜입니다. 예: {name}:"2026-12-01". 받은 것: {str(bound)[:40]}', node)
    bounds = {k: v for k, v in bounds.items() if v not in OPEN}
    if not bounds or not value.rows:
        return value
    if not any(dated):
        if bounds.keys() <= set(own):
            return value
        raise Fault('NO_DATE', f"{noun}의 행에는 {DAY}가 없어 {'·'.join(bounds)}로 거를 수 없습니다. {HOW}", node)
    since, until = bounds.get(SINCE, ''), bounds.get(UNTIL)
    kept, unknown = [], 0
    for index, row in enumerate(value.rows):
        if not index % 256:
            runtime.expression_tick()
        day = row[DAY] if dated[index] else None
        if not isinstance(day, str) or not _DAY.match(day):
            unknown += 1
        elif day[:10] >= since and (until is None or day[:10] < until):
            kept.append(row)
    if unknown:
        runtime.nouns.leave(f'{noun}.{DAY}', len(value.rows) - unknown, {f'{DAY}를 모르는 행': unknown})
    return value.with_rows(kept, lineage=value.lineage, complete=value.complete and not unknown)
