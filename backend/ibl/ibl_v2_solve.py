"""Finite search for core-table/2. Only explicit prefix constraints prune feasibility."""
from math import comb, prod

from common.expression_functions import call
from common.value_semantics import OrderResult, compare_order, integer_value
from ibl_v2_ir import Fault
from ibl_v2_types import guard


def _invalid(message):
    raise Fault("ARGUMENT_CONTRACT", "table:solve — " + message)


def _domains(args, tick):
    """Keep the first representative under the same equality as IBL unique."""
    source = args["domains"]
    if isinstance(source, list):
        if "choose" not in args:
            _invalid("목록에는 순서 없이 뽑을 개수 choose가 필요합니다.")
        size = integer_value(args["choose"])
        pool = call("unique", [source], tick)
        if size > len(pool):
            return None, [], 0
        return None, [pool] * size, comb(len(pool), size)
    if "choose" in args:
        _invalid("choose는 목록에서만 씁니다. 변수별 Record는 이름마다 하나씩 고릅니다.")
    pools = []
    for name, values in source.items():
        tick()
        if not isinstance(values, list):
            _invalid(f"domains.{name}의 허용값은 List여야 합니다.")
        pools.append(call("unique", [values], tick))
    return list(source), pools, prod(map(len, pools))


def _cost_bounds(pools, evaluate, maximize):
    """Independent integer contributions give an optimistic suffix even without replacement."""
    costs, bounds = [], [0] * (len(pools) + 1)
    for pool in pools:
        if costs and pool is pools[0]:
            costs.append(costs[0])
            continue
        row = []
        for value in pool:
            cost = integer_value(evaluate("cost", value, "Number"))
            if cost is None:
                _invalid("cost는 선택값 하나의 정수 기여도입니다. 일반 수치 평가에는 objective를 쓰세요.")
            row.append(cost)
        costs.append(row)
    extreme = max if maximize else min
    for i in reversed(range(len(pools))):
        bounds[i] = bounds[i + 1] + extreme(costs[i])
    return costs, bounds


def solve(runtime, args):
    """Depth-first enumeration. Limit counts attempted extensions, including rejected ones."""
    from ibl_v2_runtime import Binding

    mode = args.get("mode", "all")
    optimize = mode in ("min", "max")
    if optimize != ("objective" in args or "cost" in args):
        _invalid("min·max는 objective 또는 cost 하나가 필요하고 all·first는 둘 다 받지 않습니다.")
    maximize = mode == "max"
    better = OrderResult.GREATER if maximize else OrderResult.LESS
    limit = integer_value(args.get("limit", 10000))
    names, pools, total = _domains(args, runtime.expression_tick)
    size = len(pools)
    items, best = [], None
    visited = checked = pruned = 0
    stop = "exhausted"

    def evaluate(slot, row, expected):
        try:
            result = runtime.callback(args[slot], [Binding(row)]).value
            return guard(result, expected, f"table:solve.{slot}")
        except Fault as error:
            error.details.update(operation="solve", callback=slot, visited=visited)
            raise

    def consider(row, score):
        nonlocal best, checked
        checked += 1
        if "where" in args and not evaluate("where", row, "Bool"):
            return
        if optimize:
            if "objective" in args:
                score = evaluate("objective", row, "Number")
            order = better if best is None else compare_order(score, best)
            if order is None:
                _invalid("목적값끼리 비교할 수 없습니다.")
            if order == better:
                best = score
                items.clear()
            elif order != OrderResult.EQUAL:
                return
        runtime.expression_row()
        items.append(row)

    if total and limit and "cost" in args:
        costs, bounds = _cost_bounds(pools, evaluate, maximize)

    # A stack of next indices avoids materializing products or consuming Python recursion.
    # The empty product has one empty assignment. A single empty domain has none.
    indices, chosen, sums = [0], [], [0]
    while total and indices:
        runtime.expression_tick()
        depth = len(indices) - 1
        i = indices[-1]
        end = len(pools[depth]) if size else 1
        if names is None and size:
            end -= size - depth - 1  # leave enough later indices for the remaining choices
        if i >= end:
            indices.pop()
            if indices:
                chosen.pop()
                sums.pop()
            continue
        if visited >= limit:
            stop = "limit"
            break
        visited += 1
        indices[-1] += 1
        score = sums[-1]
        if "cost" in args and size:
            score += costs[depth][i]
            if best is not None and compare_order(best, score + bounds[depth + 1]) == better:
                pruned += 1
                continue
        if size:
            chosen.append(pools[depth][i])
        full = len(chosen) == size
        if full or "partial" in args:
            row = dict(zip(names, chosen)) if names is not None else {"selection": chosen.copy()}
        if "partial" in args and not evaluate("partial", row, "Bool"):
            pruned += 1
        elif full:
            consider(row, score)
            if mode == "first" and items:
                stop = "first"
                break
        else:
            indices.append(i + 1 if names is None else 0)
            sums.append(score)
            continue
        if size:
            chosen.pop()

    complete = stop == "exhausted"
    return {
        "status": "sat" if items else ("unsat" if complete else "unknown"),
        "complete": complete, "stop": stop, "total": total, "visited": visited,
        "checked": checked, "pruned": pruned, "items": items, "best": best,
        "optimal": optimize and complete and bool(items),
    }
