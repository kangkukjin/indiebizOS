"""Pareto maxima with stable ties. Maximize every score component."""
from functools import cmp_to_key

from common.value_semantics import OrderResult, compare_order
from ibl_v2_ir import Fault
from ibl_v2_types import guard


def _frontier(points, compare):
    # Lexicographic descending order excludes domination by later, distinct points.
    def lex(left, right):
        for a, b in zip(points[left], points[right]):
            order = compare(b, a)
            if order:
                return order
        return 0

    def dominates(left, right):
        # Called only with distinct points in descending order.
        return all(compare(a, b) != OrderResult.LESS
                   for a, b in zip(points[left][1:], points[right][1:]))

    keep, leaders = set(), []
    previous = None
    for current in sorted(range(len(points)), key=cmp_to_key(lex)):
        if previous is not None and not lex(previous, current):
            if previous in keep:
                keep.add(current)
            continue
        previous = current
        # In two dimensions each new maximum strictly improves the second score.
        candidates = leaders[-1:] if len(points[current]) == 2 else leaders
        if not any(dominates(i, current) for i in candidates):
            leaders.append(current)
            keep.add(current)
    return keep


def pareto(runtime, args):
    from ibl_v2_runtime import Binding

    def compare(a, b):
        runtime.expression_tick()
        order = compare_order(a, b)
        if order is None:
            raise Fault("ARGUMENT_CONTRACT", "table:pareto 점수를 서로 비교할 수 없습니다.")
        return order

    items, points = args["items"], []
    for index, row in enumerate(items):
        runtime.expression_row()
        try:
            score = runtime.callback(args["score"], [Binding(row)]).value
            guard(score, "List", "table:pareto.score")
            if len(score) < 2 or (points and len(score) != len(points[0])):
                raise Fault("ARGUMENT_CONTRACT", "table:pareto는 모든 후보에 같은 길이의 수치 목록"
                            "(지표 2개 이상)이 필요합니다.")
            for value in score:
                runtime.expression_tick()
                guard(value, "Number", "table:pareto.score의 각 지표")
            points.append(score)
        except Fault as error:
            error.details.update(operation="pareto", callback="score", row_index=index)
            raise
    keep = _frontier(points, compare)
    return [{"candidate": items[i], "score": score}
            for i, score in enumerate(points) if i in keep]
