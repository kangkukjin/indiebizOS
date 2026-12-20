"""주어진 묶음을 정수 횟수만큼 써서 항목별 요구 수량을 정확히 맞춘다.

stdin 예시 {"demand":[2,1,1],"groups":[[0,0],[1,2],[0,2]]}.
항목과 묶음 번호는 0부터다. 같은 항목의 반복은 필요한 개수다.
묶음 재사용을 허용한다. 한 번만 쓸 수 있는 항목의 수요는 1로 둔다.
목표 함수 없이 가능한 해 하나만 찾는다. 불가능 판정은 입력 후보에 한정된다.
"""
import json
import sys
from collections import Counter
from time import perf_counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix


def exact_groups(demand, groups, seconds=5):
    """Return a verified selection or the solver's termination condition."""
    if not isinstance(demand, list) or not demand or not all(
        type(d) is int and 0 <= d <= 10**9 for d in demand
    ):
        raise ValueError("demand must be a nonempty list of integers in [0, 10^9]")
    if not isinstance(groups, list):
        raise ValueError("groups must be a list of lists")
    if type(seconds) not in (int, float) or not 0 < seconds <= 240:
        raise ValueError("seconds must be in (0, 240]")
    start = perf_counter()
    rows, cols, values, upper = [], [], [], []
    for j, group in enumerate(groups):
        if not isinstance(group, list) or not group or not all(
            type(i) is int and 0 <= i < len(demand) for i in group
        ):
            raise ValueError(f"groups[{j}] must contain valid 0-based item indices")
        counts = Counter(group)
        upper.append(min(demand[i] // v for i, v in counts.items()))
        for i, v in counts.items():
            rows.append(i)
            cols.append(j)
            values.append(v)

    def result(status, items=None):
        return dict(status=status, items=items, elapsed_s=perf_counter() - start)

    if not any(demand):
        return result("feasible", [])
    if not any(upper):
        return result("infeasible")
    matrix = coo_matrix(
        (values, (rows, cols)), shape=(len(demand), len(groups))
    ).tocsc()
    remaining = seconds - (perf_counter() - start)
    if remaining <= 0:
        return result("limit")
    solved = milp(
        np.zeros(len(groups)),
        integrality=1,
        bounds=Bounds(0, upper),
        constraints=LinearConstraint(matrix, demand, demand),
        options={"time_limit": remaining},
    )
    if solved.x is None:
        return result({1: "limit", 2: "infeasible"}.get(solved.status, "unknown"))
    taken = []
    total = [0] * len(demand)
    for j, raw in enumerate(solved.x):
        count = round(float(raw))
        if not 0 <= count <= upper[j]:
            raise ArithmeticError("invalid group multiplicity")
        if count:
            taken.append(dict(group=j, count=count))
            for i in groups[j]:
                total[i] += count
    if total != demand:
        raise ArithmeticError("integer verification failed")
    return result("feasible", taken)


if __name__ == "__main__":
    print(json.dumps(exact_groups(**json.load(sys.stdin))))
