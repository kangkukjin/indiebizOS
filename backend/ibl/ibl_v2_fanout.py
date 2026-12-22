"""Bounded parallel evaluation. Only a part wait permits further independent starts."""
from common.expression_eval import Binding
from execution_capacity import fanout as bounded_fanout
from ibl_v2_ir import Fault, ResultValue
from ibl_run_parts import joining, active, PENDING


def fanout(self, node, count, fn, workers, collect=False, *, admissions=None, part_items=None):
    results, errors, states = {}, {}, ["pending"] * count
    depth = getattr(self.local, "depth", 0)
    control = getattr(self.local, "control", frozenset())
    route = getattr(self.local, "route", ()) + ((node.id, self.ordinal("fanout:" + node.id)),)
    components = getattr(self.local, "components", ())
    pure_required = getattr(self.local, "pure_required", False)
    obligations = getattr(self.local, 'obligations', ())
    outer_admissions = getattr(self.local, 'resource_admissions', ())
    lineage = getattr(self.local, 'part_chain', ())
    in_final = getattr(self.local, 'in_final', False)
    supposed, known_at = getattr(self.local, 'supposed', ()), getattr(self.local, 'known_at', None)
    waiting = {}

    def run(i):
        previous = getattr(self.local, "parallel", False)
        previous_depth = getattr(self.local, "depth", 0)
        previous_route = getattr(self.local, "route", ())
        previous_counts = getattr(self.local, "counts", {})
        previous_components = getattr(self.local, "components", ())
        previous_pure = getattr(self.local, "pure_required", False)
        previous_obligations = getattr(self.local, 'obligations', ())
        previous_admissions = getattr(self.local, 'resource_admissions', ())
        self.local.resource_admissions = outer_admissions + ((admissions[i],) if admissions else ())
        self.local.obligations = obligations
        self.local.components, self.local.pure_required = components, pure_required
        previous_control = getattr(self.local, "control", frozenset())
        self.local.route = (route + (('iteration', node.id, 0, i),)
                            if node.kind == 'call' else route + (i,))
        self.local.counts = {}
        self.local.parallel, self.local.depth = True, depth
        self.local.control = control
        previous_final = getattr(self.local, 'in_final', False)
        self.local.in_final = in_final
        previous_supposed = getattr(self.local, 'supposed', ()), getattr(self.local, 'known_at', None)
        self.local.supposed, self.local.known_at = supposed, known_at
        try:
            self.check()
            with active(self, join, i, lineage):
                return fn(i)
        finally:
            self.local.in_final = previous_final
            self.local.supposed, self.local.known_at = previous_supposed
            self.local.parallel, self.local.depth = previous, previous_depth
            self.local.route, self.local.counts = previous_route, previous_counts
            self.local.control = previous_control
            self.local.components, self.local.pure_required = previous_components, previous_pure
            self.local.obligations = previous_obligations
            self.local.resource_admissions = previous_admissions
    def accept(i, future=None):
        try:
            result = future.result() if future else run(i)
            results[i] = Binding(ResultValue(True, result.value), result.evidence, {'value': result}) if collect else result
            states[i] = "ok"
            return True
        except Fault as exc:
            if exc.kind == 'suspended' and exc.code == PENDING:
                waiting[i], states[i] = exc, 'waiting'
                return workers > 1
            errors[i], states[i] = exc, "failed"
            if collect and exc.catchable:
                eid = self.event(node, "collected_error", exc.evidence, index=i, incomplete=True)
                results[i] = Binding(ResultValue(False, error=exc.view(self.plan.source), failure=exc), frozenset({eid}))
                return True
            return False
    with joining(self, node, route, part_items, results, states, collect) as join:
        bounded_fanout(count, workers, run, accept, role="ibl_v2")
        self.local.next_cancel_check = 0.0  # Parent resumes after all started calls settle.
        fatal = [i for i, e in errors.items() if not collect or not e.catchable]
        if fatal:
            first = errors[min(fatal)]
            parents = self.parents(results.values()) | {e for error in errors.values() for e in error.evidence}
            eid = self.event(node, "coverage", parents, states=states,
                             successful_indices=sorted(results), incomplete=True)
            error = Fault(first.code, str(first), first.node,
                          kind=first.kind if not first.catchable else "partial",
                          partial=[results[i].value for i in sorted(results)],
                          details={**first.details, "coverage": states, "successful_indices": sorted(results),
                                   "errors": {str(i): self._fault_view(e) for i, e in errors.items()}})
            error.evidence = [eid]
            raise error
        if waiting:
            self.check_cancelled(force=True)
            # No partial list, failure or synthetic collect value for an unfinished child.
            pending = [p for i in sorted(waiting) for p in waiting[i].details['parts']]
            if join:
                pending.extend(join.defer())
            raise Fault(PENDING, '선택한 부분의 결정을 기다립니다.', node, kind='suspended',
                        details={'parts': pending})
        if join:
            join.settle()
    return [results[i] for i in range(count)]
