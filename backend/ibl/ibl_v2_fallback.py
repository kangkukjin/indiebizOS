"""판본 2 ?? — 호출 자체의 부분 값과 조회 함수가 가공한 부분 행을 구분한다."""
from common.expression_eval import Binding
from ibl_v2_ir import Fault, projection


def evaluate(runtime, node, env):
    left, right = node.data["left"], node.data["right"]
    try:
        # 바로 왼쪽의 정적 함수 호출만 받는다. 인자·파이프·중첩 호출로 상속하지 않는다.
        return runtime.eval(left, env, fallback=node)
    except Fault as exc:
        if not exc.catchable:
            raise
        kept = getattr(exc, "kept_partial", None)
        kept = kept if kept is not None and kept[0] == id(left) else None
        eid = runtime.event(node, "recovered", exc.evidence, error=projection(exc.view(runtime.plan.source)),
                            **({"partial_kept": True, **kept[2]} if kept else {}))
        if kept:
            return Binding(kept[1], frozenset({eid}))
        result = runtime.eval(right, env)
        return result.with_roots(result.evidence | {eid})


def _row_expression(expr, name, value):
    """한 목록에 행별 연산과 범위 선택만 한다. 합계·단건 판정·동적 호출은 자동 복구하지 않는다."""
    from ibl_v2_compile import PURE_KINDS
    from ibl_v2_learning import walk_nodes
    from common.expression_ops import free_names
    for part in walk_nodes(expr):
        if part.kind not in PURE_KINDS or part.kind in ("named_call", "callable_ref"):
            return False
        if part.kind == "pure_call" and part.data["fn"].kind != "builtin":
            return False
    while expr.kind in ("pure_call", "slice"):
        if expr.kind == "slice":
            if name in free_names([expr.data[k] for k in ("lower", "upper", "stride")]):
                return False
            expr = expr.data["base"]
        else:
            args = expr.data["args"]
            if (expr.data["fn"].data["name"] not in ("map", "filter") or len(args) != 2
                    or args[1].kind != "lambda" or name in free_names(args[1])):
                return False
            expr = args[0]
    if isinstance(value, dict):
        if expr.kind != "field" or expr.data["key"] != "items":
            return False
        expr = expr.data["base"]
    return expr.kind == "ref" and expr.data["name"] == name


def project_read(runtime, fallback, definition, local, operation):
    """실패한 호출을 되풀이하지 않고 같은 함수 프레임에서 반환식만 한 번 계산한다."""
    try:
        return operation()
    except Fault as exc:
        kept = getattr(exc, "kept_partial", None)
        if (not exc.catchable or not kept or not getattr(exc, "partial_read", False)
                or not kept[2].get("partial_rows")):
            raise
        body = definition.data["body"].data.get("statements", ())
        if len(body) != 2 or body[0].kind != "bind" or body[1].kind != "return":
            raise
        name, source = body[0].data["name"], body[0].data["value"]
        expr = body[1].data["value"]
        if (source.kind != "call" or id(source) != kept[0]
                or not _row_expression(expr, name, kept[1])):
            raise

        rows = Binding(kept[1], frozenset(exc.evidence))
        try:
            result = runtime.eval(expr, {**local, name: rows}, control=rows.evidence)
        except Fault as transform:
            if not transform.catchable:
                raise
            # 둘 다 근거에 남긴다. 오른쪽 대체값은 바깥 ?? 에서 한 번만 평가한다.
            exc.evidence = sorted(set(exc.evidence) | set(transform.evidence))
            raise exc from transform
        eid = runtime.event(fallback, "recovered", exc.evidence,
                            error=projection(exc.view(runtime.plan.source)),
                            partial_kept=True, projected_rows=len(result.value), **kept[2])
        return result.controlled({eid})
