"""Unweighted BFS. Expand a vertex once, retain shortest ties without revisiting it."""
from common.value_semantics import equality_bucket, integer_value, values_equal
from ibl_v2_ir import Fault
from ibl_v2_types import guard


def trace(runtime, args):
    from ibl_v2_runtime import Binding

    tick = runtime.expression_tick
    depth = integer_value(args["depth"]) if "depth" in args else None
    limit = integer_value(args.get("limit", 1000))
    path_limit = integer_value(args.get("path_limit", 10000))
    expand = args.get("mode", "first") == "all"
    if not expand and "path_limit" in args:
        raise Fault("ARGUMENT_CONTRACT", "table:trace의 path_limit은 mode=all에만 지정합니다.")
    index, rows = {}, []
    emitted = 0

    def discover(node, distance):
        if node is None:
            raise Fault("ARGUMENT_CONTRACT", "table:trace의 출발점과 연결 대상에는 null을 쓸 수 없습니다.")
        bucket = index.setdefault(equality_bucket(node), [])
        for pos in bucket:
            tick()
            if values_equal(node, rows[pos]["node"]):
                return pos
        if len(rows) >= limit:
            raise Fault("ARGUMENT_CONTRACT", "table:trace 방문 한도 초과. depth를 줄이거나 limit을 높이세요.")
        runtime.expression_row()
        bucket.append(len(rows))
        rows.append(dict(node=node, depth=distance, paths=[], count=0))
        return len(rows) - 1

    start = args["start"]
    discover(start, 0)
    rows[0].update(paths=[[start]], count=1)
    emitted = 1
    cursor = 0
    # All parents of a vertex have been processed before it reaches the queue head.
    while cursor < len(rows):
        tick()
        parent = rows[cursor]
        level = parent["depth"]
        if depth is not None and level == depth:
            break
        try:
            adjacent = runtime.callback(args["next"], [Binding(parent["node"])]).value
            guard(adjacent, "List", "table:trace.next")
        except Fault as error:
            error.details.update(operation="trace", callback="next", row_index=cursor, depth=level)
            raise
        seen = set()
        for node in adjacent:
            tick()
            pos = discover(node, level + 1)
            child = rows[pos]
            if child["depth"] != level + 1 or pos in seen:
                continue
            seen.add(pos)
            child["count"] += parent["count"]
            if not expand and child["paths"]:
                continue
            for prefix in parent["paths"]:
                if expand and emitted >= path_limit:
                    raise Fault("ARGUMENT_CONTRACT", "table:trace 경로 한도 초과. path_limit을 높이거나 "
                                "mode=first로 대표 경로와 전체 최단 경로 수를 구하세요.")
                # Charge for every copied vertex, including on long single chains.
                for _ in prefix:
                    tick()
                child["paths"].append(prefix + [child["node"]])
                emitted += 1
        cursor += 1
    return dict(items=rows, complete=cursor == len(rows),
                unexpanded=[r["node"] for r in rows[cursor:]])
