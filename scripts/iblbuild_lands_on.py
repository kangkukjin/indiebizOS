"""iblbuild_lands_on.py — 회원 개방 선언(lands_on) 검증 (2026-09-14, 외부 서비스 앱 1단계).

iblbuild_validators 에서 분가(1500줄 규칙). 정본 설계: docs/EXTERNAL_SERVICE_APP_HANDOFF.md §3-4·§3-6.
"""
from pathlib import Path
import re

VALID_LANDS_ON = {"hub", "body"}


def member_side_effect(action: dict) -> bool:
    """회원에게 열린 op 만으로 본 부작용 여부.

    허브에서 돌지 않는 op 는 세지 않는다 — `ops.lands_on: {<op>: false}` 로 회원에게 닫은 op 와, `body` 로 보내
    회원의 자리에만 흔적을 남기는 op. 남은 op 가 모두 `ops.side_effect: false` 로 선언돼 있으면 그 액션은 허브에서
    읽기 전용이다(예: 검색은 허브에서 돌고 내려받기는 회원의 자리로 가는 [sense:paper], 2026-12-10).
    """
    from iblbuild_derive import declared_side_effect
    ops = action.get("ops") or {}
    overrides = ops.get("lands_on") if isinstance(ops.get("lands_on"), dict) else {}
    closed = {op for op, destination in overrides.items() if destination in (False, "body")}
    values = ops.get("values") or {}
    flags = ops.get("side_effect") if isinstance(ops.get("side_effect"), dict) else {}
    returns = ops.get("returns") if isinstance(ops.get("returns"), dict) else {}
    remaining = [op for op in values if op not in closed]
    if closed and remaining and all(flags.get(op) is False and returns.get(op) != "effect" for op in remaining):
        return False
    return declared_side_effect(action)


def validate_lands_on(data: dict, root: Path) -> list[str]:
    """회원 개방 선언(2026-09-14, docs/EXTERNAL_SERVICE_APP_HANDOFF.md §3-4·§3-6).

    - `lands_on: body` → `limb_op`(dict, op 필수). member_transform:module:function은
      패키지 안의 감사된 임시 처리기이며 path_audited가 필수다. 영속 결과는 기기에 저장한다.
    - `lands_on: hub`  → `path_audited: {at, impl}` 필요, impl 은 그 패키지 실행 소스의 현재 지문과
      일치해야 한다(옛 감사 표식으로 바뀐 코드를 자동 개방하지 않는다). 부작용 액션은 hub 불가
      (주인 디스크를 쓴다). 회원 대화의 질문 전용 코어는 member_private로 지정하고 라우터·저장소를 함께 감사한다.
    - `others` 노드는 lands_on 을 받지 않는다(헌법 — 회원이 주인 이름으로 남에게 닿지 않는다).
    - lands_on 없이 limb_op/path_audited 만 있으면 오류(선언 불완전).
    """
    from iblbuild_derive import build_tool_index, handler_fingerprint, declared_side_effect
    from copy import deepcopy
    # op별 목적지도 같은 감사 규칙을 적용한다. 이름을 엔진에 하드코딩하지 않는다.
    data = deepcopy(data)
    override_issues = []
    for node_name, node in (data.get("nodes") or {}).items():
        actions = node.get("actions") or {}
        for name, action in list(actions.items()):
            ops = action.get("ops") or {}
            overrides = ops.get("lands_on", {})
            if not isinstance(overrides, dict):
                override_issues.append(f"{node_name}:{name} — ops.lands_on은 op별 객체여야 한다")
                continue
            for op, destination in overrides.items():
                if (op not in (ops.get("values") or {}) or
                        destination not in ("hub", "body", False) or
                        not action.get("lands_on")):
                    override_issues.append(f"{node_name}:{name} — 잘못된 ops.lands_on {op}: {destination}")
                    continue
                if destination is False:
                    continue
                variant = {**action, "lands_on": destination,
                           "returns": (ops.get("returns") or {}).get(op, action.get("returns"))}
                variant.pop("ops", None)
                flag = (ops.get("side_effect") or {}).get(op, action.get("side_effect"))
                if flag is not None:
                    variant["side_effect"] = flag
                if destination == "hub":
                    variant.pop("member_transform", None)
                    variant.pop("limb_op", None)
                actions[f"{name}/{op}"] = variant
    issues: list[str] = []
    issues.extend(override_issues)
    tool_index = build_tool_index(root)
    nodes = data.get("nodes", {}) if isinstance(data, dict) else {}
    for node_name, node in nodes.items():
        if not isinstance(node, dict):
            continue
        for action_name, action in (node.get("actions") or {}).items():
            if not isinstance(action, dict):
                continue
            q = f"{node_name}:{action_name}"
            lo = action.get("lands_on")
            if lo is None:
                if any(action.get(k) is not None for k in ("limb_op", "path_audited", "member_transform")):
                    issues.append(f"{q} — limb_op/path_audited 는 lands_on 선언과 함께여야 한다")
                continue
            if node_name == "others":
                issues.append(f"{q} — others 노드는 회원 개방(lands_on) 불가(헌법)")
                continue
            if lo not in VALID_LANDS_ON:
                issues.append(f"{q} — 잘못된 lands_on '{lo}' (허용: {', '.join(sorted(VALID_LANDS_ON))})")
                continue
            if lo == "body":
                lop = action.get("limb_op")
                if not isinstance(lop, dict) or not isinstance(lop.get("op"), str) or not lop["op"]:
                    issues.append(f"{q} — lands_on: body 는 limb_op {{op, ...}} 번역표가 필요하다")
                if action.get("member_transform") is None:
                    continue
            transform = action.get("member_transform")
            op_overrides = (action.get("ops") or {}).get("lands_on")
            # 허브 낱말이라도 op 하나를 회원의 자리로 보내면 그 op 의 번역표·변환기를 액션에 싣는다.
            sends_op_to_body = isinstance(op_overrides, dict) and "body" in op_overrides.values()
            if transform is not None and ((lo != "body" and not sends_op_to_body) or not isinstance(transform, str) or not re.fullmatch(r"[a-z_][a-z_0-9]*:[a-z_][a-z_0-9]*", transform)):
                issues.append(f"{q} — member_transform은 body 전용 module:function 선언이다")
            # hub 또는 body의 감사된 임시 변환
            shared = action.get('resource_scope') == 'app_shared'
            private = (action.get('resource_scope') == 'member_private' and lo == 'hub'
                       and node_name == 'self' and (
                           action.get('router') == 'system' and action.get('func') in ('ask_user', 'task_op')
                           or action.get('router') == 'workflow_engine') and not action.get('tool'))
            if not private and (action.get('resource_scope') not in (None, 'app_shared') or shared and lo != 'hub'):
                issues.append(f'{q} — resource_scope는 감사된 hub의 app_shared만 허용')
            if lo == "hub" and member_side_effect(action) and not shared and not private:
                issues.append(f"{q} — 부작용 액션은 lands_on: hub 불가(주인 디스크를 쓴다) — body 로 선언하라")
            pa = action.get("path_audited")
            if not isinstance(pa, dict) or not pa.get("at") or not pa.get("impl"):
                issues.append(f"{q} — 허브 실행/변환은 path_audited {{at, impl}} 감사 표식이 필요하다")
                continue
            dependencies = pa.get('dependencies', {})
            if shared and not dependencies:
                issues.append(f'{q} — 공유 자원은 backend 의존 지문이 필요하다')
            if isinstance(dependencies, dict):
                import hashlib
                for relative, expected in dependencies.items():
                    rel = Path(relative)
                    dependency_root = (root / 'backend').resolve() if rel.parts and rel.parts[0] == 'backend' else root.resolve()
                    path = (root / rel).resolve()
                    if rel.is_absolute() or '..' in rel.parts or not path.is_relative_to(dependency_root) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                        issues.append(f'{q} — 의존 구현 지문 불일치: {relative}')
            else:
                issues.append(f'{q} — dependencies는 경로:지문 객체여야 한다')
            tool = action.get("tool")
            pkg_dir = tool_index[tool][0] if tool and tool in tool_index else None
            if private:
                required = {'backend/ibl/ibl_routing.py', 'backend/ibl/ibl_questions.py'}
                if not isinstance(dependencies, dict) or not required.issubset(dependencies) or pa['impl'] != (action.get('func') or action['router']):
                    issues.append(f'{q} — 회원 전용 질문 처리기와 의존 지문이 필요하다')
                continue
            if pkg_dir is None:
                issues.append(f"{q} — hub 개방은 패키지 핸들러 액션만 가능(구현 지문 대상 없음)")
                continue
            if transform and isinstance(transform, str) and not (pkg_dir / (transform.split(":")[0] + ".py")).is_file():
                issues.append(f"{q} — member_transform 모듈이 패키지에 없다")
            fp = handler_fingerprint(pkg_dir)
            if str(pa.get("impl")) != fp:
                issues.append(f"{q} — path_audited.impl '{pa.get('impl')}' ≠ 현재 지문 '{fp}' — 핸들러가 바뀌었다. "
                              f"재감사 뒤 지문을 갱신하라(자동 개방 없음)")
    return issues
