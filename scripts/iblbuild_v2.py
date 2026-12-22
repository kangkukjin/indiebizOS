"""Builder seam for the edition 2 contract validator (runtime owns semantics)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import boot_paths  # noqa: E402,F401
from ibl_v2_adapters import validate_contract
from vocabulary_state import inventory_scope


# 한 카탈로그를 검사할 때 액션마다 같은 설치 파일들을 다시 stat하지 않는다.
@inventory_scope(pinned=True)
def validate_v2_contracts(data):
    from ibl_noun_yields import forms_of
    issues = forms_of(data.get("nodes"))[1]
    for name, node in (data.get("nodes") or {}).items():
        if not isinstance(node, dict):
            continue
        for action, entry in (node.get("actions") or {}).items():
            if not isinstance(entry, dict):
                continue
            if "result_guidance" in entry:
                issues.extend(f"{name}:{action} result_guidance: {p}" for p in _guidance_problems(entry))
            if "thing_args" in entry:
                from ibl_noun_yields import argument_problems
                issues.extend(f"{name}:{action} thing_args: {p}" for p in argument_problems(entry))
            if "yields" in entry:
                from ibl_noun_yields import problems as yield_problems
                issues.extend(f"{name}:{action} yields: {p}" for p in yield_problems(entry))
            if entry.get("pipe_in"):
                from ibl_v2_contracts import handler_contract
                contract = entry.get("callable_contract") or handler_contract(name, action, entry, set((entry.get("params") or {})))
                if not contract.get("pipe_input"):
                    issues.append(f"{name}:{action}: pipe_in 소비자에는 파이프 입력 계약이 필요합니다")
            # Multi-source consumers already declare their input topology. An
            # opaque JSON fallback cannot carry that topology into current IBL.
            flow = entry.get('flow') or {}
            if (flow.get('accepts') in {'items', 'prose', 'prose|items', 'items|prose'}
                    and entry.get('func') != 'table_each'):
                contract = entry.get('callable_contract') or {}
                receiver = contract.get('pipe_input')
                if not receiver or receiver not in contract.get('params', {}):
                    issues.append(f'{name}:{action}: 단항 flow에 callable_contract.pipe_input과 입력 인자 선언이 필요합니다')
                adapter = contract.get('adapter', {})
                if (adapter.get('protocol') == 'legacy-envelope'
                        and receiver not in adapter.get('input_envelopes', [])):
                    issues.append(f'{name}:{action}: 단항 봉투 입력의 근거를 adapter.input_envelopes에 연결하세요')
            if flow.get('accepts') in {'pair', 'same-kind'}:
                qualified = f'{name}:{action}'
                contract = entry.get('callable_contract') or {}
                bundle = flow.get('input_bundle_param')
                if not bundle or contract.get('pipe_input') != bundle:
                    issues.append(f'{qualified}: 결합 flow의 input_bundle_param을 callable_contract.pipe_input으로 연결하세요')
                params = entry.get('params') or {}
                for key in [bundle, *(flow.get('input_params') or [])]:
                    if not key:
                        continue
                    declared = params.get(key)
                    kinds = declared if isinstance(declared, list) else [declared]
                    if 'array' not in kinds or (key != bundle and 'object' not in kinds):
                        issues.append(f'{qualified}: 결합 입력 {key}에 컨테이너 타입(array/object)을 선언하세요')
                    if key not in contract.get('params', {}):
                        issues.append(f'{qualified}: 결합 입력 {key}가 callable_contract.params에 없습니다')
            if isinstance(entry, dict) and "callable_contract" in entry:
                try:
                    validate_contract(entry["callable_contract"])
                except (ValueError, KeyError, TypeError) as exc:
                    issues.append(f"{name}:{action} callable_contract: {exc}")
                # 손으로 쓴 계약이 op 허용값을 따로 적었다면 ops 선언과 같아야 한다 — 투영(project_ops)은
                # 선언 계약의 값을 덮지 않으므로, 어긋나면 한쪽이 조용히 이긴다(76회차 T19).
                # 별칭 표는 한 벌 — 액션 aliases 가 핸들러 인자와 실행 계약 별칭의 단일 소스다(79회차 B79-8).
                # 투영된 계약도 판본 2 검증기를 통과해야 한다(별칭이 선언 인자를 가리키는지 등).
                from ibl_v2_contracts import alias_projection, declared_contract
                _, alias_problems = alias_projection(entry["callable_contract"], entry)
                issues.extend(f"{name}:{action} callable_contract.aliases: {p}" for p in alias_problems)
                try:
                    validate_contract(declared_contract(entry))
                except (ValueError, KeyError, TypeError) as exc:
                    issues.append(f"{name}:{action} 투영된 callable_contract: {exc}")
                declared_ops = ((entry["callable_contract"] or {}).get("enums") or {}).get("op")
                op_values = list(((entry.get("ops") or {}).get("values") or {}))
                if declared_ops is not None and op_values and sorted(declared_ops) != sorted(op_values):
                    issues.append(f"{name}:{action} callable_contract.enums.op {sorted(declared_ops)} ≠ ops.values {sorted(op_values)}")
            if entry.get("callable_contract"):
                # 제안 어휘 ⊆ 핸들러 허용 키(79회차 B79-8): 계약이 아는 인자를 핸들러 검사가 "미인식"이라 부르면
                # 경고가 자기 제안과 모순된다. 계약 인자는 액션 params(→스키마)나 aliases 로 핸들러에도 선언하라.
                from ibl_param_vocab import vocab_outside_allowed
                try:
                    outside = vocab_outside_allowed(name, action, entry)
                except Exception:  # 판정 재료(tool.json) 부재 — 다른 관문이 신선도를 본다
                    outside = set()
                if outside:
                    issues.append(f"{name}:{action}: 계약·제안 어휘 {sorted(outside)} 가 핸들러 허용 키에 없습니다 "
                                  "— 액션 params 또는 aliases 에 선언하세요")
            support = entry.get("param_support") if isinstance(entry, dict) else None
            if support is not None:
                issues.extend(f"{name}:{action} param_support: {p}" for p in _param_support_problems(support, entry))
    return issues


def _guidance_problems(entry):
    rows = entry['result_guidance']
    if not isinstance(rows, list) or not rows:
        yield "안내 목록이 필요합니다"
        return
    operations = (entry.get('ops') or {}).get('values') or {}
    for i, row in enumerate(rows):
        if (not isinstance(row, dict) or set(row) - {'field', 'when', 'nullable', 'absent', 'kind', 'hint'}
                or not all(isinstance(row.get(k), str) and row[k].strip() for k in ('field', 'hint'))):
            yield f"{i}번 항목의 field·hint 또는 키를 확인하세요"
            continue
        if (row.get('kind', 'Unknown') not in ('Record', 'Unknown')
                or any(type(row[k]) is not bool for k in ('nullable', 'absent') if k in row)
                or row.get('absent') and (row.get('nullable') or 'kind' in row)
                or not (row.get('absent') or row.get('nullable') or row.get('kind') == 'Record')):
            yield f"{i}번 항목의 kind·nullable·absent 선언을 확인하세요"
        when = row.get('when', {})
        if not isinstance(when, dict):
            yield f"{i}번 when은 매핑이어야 합니다"
            continue
        for key, value in when.items():
            options = value if isinstance(value, list) else [value]
            if (not isinstance(key, str) or not options
                    or any(type(v) not in (str, bool, int) for v in options)
                    or key == 'op' and operations and any(v not in operations for v in options)):
                yield f"{i}번 when의 조건을 확인하세요 ({key})"


def _param_support_problems(support, entry):
    """param_support 선언 검사 — 축·선택 인자는 선언 인자, 값 표의 인자는 선택 인자, 별칭은 있는 값을 가리킨다."""
    if not isinstance(support, dict):
        return ["매핑이어야 합니다"]
    axis, params, table = support.get("axis"), support.get("params") or [], support.get("values") or {}
    declared = set((entry.get("params") or {})) | set((entry.get("aliases") or {}))
    problems = []
    if not axis or not table:
        problems.append("axis·values 가 필요합니다")
    for key in params:
        if key not in declared:
            problems.append(f"선택 인자 {key} 가 params 선언에 없습니다")
    for value, accepted in table.items():
        if not isinstance(accepted, dict):
            problems.append(f"{value}: 받는 인자 매핑이어야 합니다")
            continue
        for key, choices in accepted.items():
            if key not in params:
                problems.append(f"{value}.{key} 가 params 목록에 없습니다")
            if not (choices == "any" or (isinstance(choices, list) and choices)):
                problems.append(f"{value}.{key}: any 또는 허용 값 목록")
    for alias, target in (support.get("aliases") or {}).items():
        if target not in table:
            problems.append(f"별칭 {alias} → 없는 값 {target}")
    if support.get("default") and support["default"] not in table:
        problems.append(f"기본값 {support['default']} 가 values 에 없습니다")
    return problems
