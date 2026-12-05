"""One access summary for static checks and whole-branch runtime admission.

Admission precedes fanout, so reservations last for the entire branch, including
read/compute/write. Unknown internal targets require an explicit sequence. No
thread waits for a resource: cancellation and approval cannot strand locks.
"""
from dataclasses import dataclass
import copy

from ibl_v2_ir import Fault, Node
from ibl_v2_types import Type, UNKNOWN, infer, ordered_list


@dataclass(frozen=True)
class Access:
    mode: str
    resources: tuple | None
    action: str
    declared: bool
    relations: tuple = ()
    # 선언이 가리키는 자원 영역들. 값이 아직 정해지지 않아도(resources=None) 어느 영역 안인지는 안다.
    # None = 선언이 없어 영역조차 모른다.
    realms: tuple | None = None

    def scope(self):
        """이 접근이 닿을 수 있는 영역 집합, 모르면 None."""
        if self.resources is not None:
            return {realm for realm, _identity, _inode in self.resources}
        return None if self.realms is None else set(self.realms)


def accesses(spec, contract, args, action, *, runtime=False, argument_types=None):
    from ibl_callable_contract import resource_values
    from ibl_run_journal import call_resources
    effects = set(contract['effects'])
    result = set()
    for mode in ('read', 'write'):
        declaration = contract.get(mode + '_resources')
        # 자원 선언은 낱말 단위, 효과는 op 단위다 — 고른 op 가 하지 않는 방식의 선언은 접근이 아니다.
        # 읽기만 하는 op 가 낱말의 쓰기 선언 때문에 쓰기로 잡히면 같은 대상을 읽는 두 가지가 서로 막힌다.
        # 쓰는 op 는 읽기도 한다 — 읽기 선언이 있으면 그것도 접근이다.
        if mode == 'write':
            applies = bool(effects & {'write_external', 'unknown'})
        else:
            applies = 'read_external' in effects or bool(declaration) and bool(effects & {'write_external', 'unknown'})
        if not applies:
            continue
        if runtime:
            values = call_resources(spec, contract, args, mode,
                                    allow_bare=spec.resource_identity is None)
            resources = None if values is None else tuple(
                (r, p, tuple(i) if i else None) for r, p, i in values)
        else:
            values = resource_values(declaration, args, spec.resource_identity,
                                     nested=contract.get('nested_contracts')) if declaration else None
            resources = None if values is None else tuple((r, p, None) for r, p in values)
        from ibl_v2_requirements import origin
        relations = []
        for realm, selector in (declaration or {}).items():
            params = selector if isinstance(selector, list) else [selector] if isinstance(selector, str) else [selector['param'], selector.get('fallback')]
            for name in params:
                if not isinstance(name, str):
                    continue
                typ = (argument_types or {}).get(name, UNKNOWN)
                head, dot, field = name.partition('.')
                if dot:  # 중첩 부품의 인자 — 바깥 인자 레코드의 그 필드가 값의 출처다.
                    typ = dict(getattr((argument_types or {}).get(head), 'fields', ())).get(field, UNKNOWN)
                if (variable := origin(typ)):
                    relations.append((realm, name, variable))
        result.add(Access(mode, resources, action, bool(declaration), tuple(relations),
                          tuple(sorted(declaration)) if declaration else None))
    return result


def conflicts(left, right, *, unresolved=False):
    from ibl_run_journal import resources_overlap
    result = set()
    for a in left:
        for b in right:
            if a.mode == b.mode == 'read':
                continue
            if a.resources is None or b.resources is None:
                if not unresolved:
                    continue
                # 값이 정해지지 않은 자원도 선언한 영역 밖으로는 나가지 않는다 — 두 접근의 영역이 서로 다르면
                # 겹칠 수 없다(작업 참조를 기다리는 읽기와 다른 기기에 대한 쓰기). 영역을 모르면 종전대로 충돌이다.
                left_scope, right_scope = a.scope(), b.scope()
                if left_scope is not None and right_scope is not None and not left_scope & right_scope:
                    continue
            if resources_overlap(a.resources, b.resources):
                result.add((a.action, b.action))
    return result


def runtime_type(value, compiler):
    """Retain actual bindings once per shared value DAG; exhaustion stays unknown."""
    from common.expression_ops import CallableRef, Closure
    from common.expression_ir import ResultValue
    # Dataset structure is bounded; known scalar targets and callable identities
    # must not disappear merely because an earlier binding consumed that budget.
    if isinstance(value, str):
        return Type('Text', literal=value)
    if type(value) is int:
        # 가지별 항목이 정수면 그 값이 자원 정체의 재료다(2026-10-28 긴문장 100회차 L100-2):
        # infer() 는 리터럴 없는 Number 를 돌려줘 f"…${$it}"·text($it) 로 만든 경로가 미해소 → 독립 자원인데 거절됐다.
        return Type('Number', literal=value)
    if isinstance(value, CallableRef):
        node = Node('callable_ref', 0, 0, {'node': value.node, 'action': value.action})
        return compiler.reference_type(node, {value.action: value.symbol} if value.symbol else {})
    if isinstance(value, ResultValue):
        from ibl_v2_types import NEVER
        return Type('Result', item=runtime_type(value.value, compiler) if value.ok else NEVER)
    if not isinstance(value, (list, dict, Closure)):
        return infer(value)
    memo = getattr(compiler, 'runtime_types', None)
    if memo is None:
        compiler.runtime_types = memo = {}
    key = id(value)
    if key in memo:
        return memo[key]
    if len(memo) >= 4096:
        return UNKNOWN
    memo[key] = UNKNOWN  # cycle guard, never a proof of absent effects/resources
    if isinstance(value, list):
        result = ordered_list(runtime_type(v, compiler) for v in value)
    elif isinstance(value, dict):
        result = Type('Record', tuple((k, runtime_type(v, compiler)) for k, v in value.items()), open=False)
    elif isinstance(value, Closure):
        node = Node('lambda', value.body.start, value.body.end,
                    {'params': value.params, 'body': value.body})
        result = compiler.lambda_type(node, {k: runtime_type(v.value, compiler) for k, v in value.env.items()}, {}, frozenset())
    else:
        result = infer(value)
    memo[key] = result
    return result


def with_unknown(access_log, effects):
    result = set(access_log)
    if 'unknown' in effects:
        result.add(Access('write', None, '<input-dependent>', False))
    return result


def describe_accesses(access_log, effects=()):
    from ibl_v2_ir import digest
    rows = []
    for access in with_unknown(access_log, effects):
        rows.append({'mode': access.mode, 'action': access.action,
                     'resource_state': 'unresolved' if access.resources is None else 'resolved',
                     'resource_hash': digest(access.resources) if access.resources is not None else None,
                     'declared': access.declared,
                     'relations': [{'realm': realm, 'argument': name, 'variable': list(variable[:3]),
                                    'path': list(variable[3]) if len(variable) > 3 else [],
                                    **({'application': variable[4]} if len(variable) > 4 else {})}
                                   for realm, name, variable in access.relations]})
    rows.sort(key=lambda row: (row['action'], row['mode'], str(row['resource_hash']), str(row['relations'])))
    return {'protocol': 'ibl-access/1', 'entries': rows[:24], 'omitted': max(0, len(rows) - 24)}


def admit(runtime, node, branches):
    """Analyze actual bindings without invoking tools or applying user callbacks."""
    from ibl_v2_compile import Compiler
    plan = runtime.plan
    if plan.effects <= {'pure', 'read_external', 'model'}:
        return []
    summaries, ordered = set(), []
    for branch, env in branches:
        runtime.check()
        compiler = Compiler(plan.source, plan.registry, {}, plan.definitions)
        compiler.resource_runtime = True
        compiler.functions = copy.deepcopy(plan.functions)
        compiler.semantic_functions = copy.deepcopy(plan.semantic_functions)
        compiler.function_scopes = copy.deepcopy(plan.function_scopes)
        types = {k: runtime_type(v.value, compiler) for k, v in env.items()}
        compiler.visit(copy.deepcopy(branch), types, {})
        if compiler.issues:
            raise Fault('PARALLEL_RESOURCE_UNKNOWN', '병렬 구간의 접근 요약을 확정할 수 없습니다.',
                        node, kind='protocol', details={'issues': compiler.issues[:4]})
        current = frozenset(with_unknown(compiler.access_log, compiler.effects))
        for previous in summaries:
            overlap = conflicts(previous, current, unresolved=True)
            if overlap:
                raise Fault('PARALLEL_RESOURCE_CONFLICT',
                            '병렬 가지의 읽기/쓰기 자원 독립성을 확보할 수 없습니다. 가지를 순차(;·parallel:1)로 돌리거나, '
                            '가지마다 자원이 글자로 정해지게 하세요(리터럴·`+`·f"${…}"). 효과 미상 호출(파일 스크립트 등)은 '
                            '효과를 선언한 등록 스크립트로 바꾸어야 병렬이 됩니다.',
                            node, kind='protocol', details={'actions': sorted(overlap)})
        summaries.add(current)
        ordered.append(current)
        if len(summaries) > 1024:
            raise Fault('PARALLEL_RESOURCE_LIMIT', '자원 구간이 1024개를 넘습니다. 명시적으로 묶음을 나누세요.', node, kind='budget')
    return ordered


def ensure_admitted(runtime, spec, contract, args, *, force=False, known=False):
    """Steering cannot enlarge any enclosing branch's admitted access set.

    Admission already rejects unknown cross-branch conflicts. Keep each mode's
    unresolved entry conservative, and require known targets to remain among the
    admitted identities. Inodes may change after an ordinary atomic file write;
    path identity is retained, while original admission still checks hardlinks.
    Explicit write retargeting (known=True) cannot use an unresolved reservation
    as a resource grant. This is not a lock against external filesystem mutations.
    """
    reservations = getattr(runtime.local, 'resource_admissions', ())
    if not reservations or not (force or getattr(runtime, 'control_resource_guard', False)):
        return
    from ibl_callable_contract import WHOLE_REALM
    current = accesses(spec, contract, args, '<invocation>', runtime=True)
    for reserved in reservations:
        for access in current:
            same_mode = [item for item in reserved if item.mode == access.mode]
            scope = access.scope()
            if not known and any(item.resources is None and (item.realms is None or (
                    scope is not None and scope <= set(item.realms))) for item in same_mode):
                continue  # Already admitted as unknown against every sibling (within that realm).
            allowed = {(r, p) for item in same_mode for r, p, _inode in (item.resources or ())}
            # 영역 전체로 입장한 예약은 그 영역의 어느 열쇠든 덮는다(거꾸로 — 열쇠로 입장해 영역 전체를 건드리는 것 — 은 벗어남).
            if access.resources is None or any(
                    (r, p) not in allowed and (r, WHOLE_REALM) not in allowed for r, p, _inode in access.resources):
                raise Fault('PARALLEL_RESOURCE_CHANGED',
                            '조향 이후의 호출이 병렬 진입 때 확인한 자원 범위를 벗어납니다. 효과를 시작하지 않습니다.',
                            kind='protocol', details={'mode': access.mode})
