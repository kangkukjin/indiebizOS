"""capability_card.py — 몸의 명함 (실험 1: 몸 독립 소통 연구)

두 indiebizOS 가 서로의 어휘를 통째로 학습하는 대신, 각자 자기 레지스트리에서
파생한 자기소개(명함)를 주고받는다. 연구 질문: "공통어휘(표준 코어)는 주어졌다
치고, 명함 교환만으로 서로 소통할 수 있는가."

명함 원칙 (설계 결정):
- 손으로 쓰지 않는다 — 레지스트리(빌드 산출물=단일 진실)에서 파생. 진실과 어긋날 수 없음.
- 표준 코어(always_on 노드: self/others/table)는 싣지 않는다 — 공통어휘 전제.
  standard.core_nodes 로 목록만 표기(버전 대조용).
- desc 만 싣고 파라미터 시그니처는 싣지 않는다 — 상대는 내 코드를 조립하지 않는다.
  자연어로 부탁하고, params 는 내 컴파일러(내 AI + 내 사전)의 일.
- 각 몸은 자기가 실제 실행 가능한 것만 소개한다: 폰=phone_manifest.runnable_actions,
  컴퓨트 몸=phone_only 제외. AI 어휘 밖(prompt_hidden)·미구현(stub)도 제외 —
  부탁받아도 내 컴파일러가 못 찾는 것을 광고하지 않는다.
- dictionary_hash 로 신선도 대조(같은 사전=같은 명함, 어휘 변경=hash 변경 → 재교환).
"""
import hashlib
import json
import os
import re
import time
from typing import Any, Dict, List


def _registry() -> Dict:
    from ibl_registry import load_nodes_installed
    return load_nodes_installed() or {"nodes": {}}


# 소유 판정(self_can_run·foreign_actions·code_is_own)은 ibl_registry(사전층)로
# 이동 — 해마·카탈로그가 명함 모듈을 import 하지 않게 (2026-08-05 ⑦). 명함이 실제로
# 쓰는 것은 self_can_run 뿐이라, 이동기의 재수출(foreign_actions·code_is_own)은
# 소비자 0 을 확인하고 걷었다 — 소비처는 ibl_registry 직수입이 정착 (2026-08-24).
from ibl_registry import installed_action_visible, self_can_run
from runtime_utils import in_generation
from vocabulary_state import inventory_scope


def action_entry(node: str, action: str, cfg: dict) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"act": f"{node}:{action}",
                             "desc": cfg.get("description", "")}
    ops = cfg.get("ops")
    if isinstance(ops, dict) and isinstance(ops.get("values"), dict):
        entry["ops"] = list(ops["values"].keys())
    return entry


# 한 장의 모든 판정은 같은 재고를 본다. 다음 요청은 사전과 활성 원장을 다시 확인한다.
@inventory_scope(pinned=True)
def build_card(detail: str = "full") -> Dict[str, Any]:
    """자기 명함 파생. detail: full(액션 desc 전부) | summary(노드·그룹 집계만)."""
    data = _registry()
    # 봉인 세대의 패키지 파일은 불변이다. load_nodes_installed 가 매번 활성 판본을
    # 대조하고 바뀌면 설치 필터까지 다시 돌리므로 같은 파일 검사를 반복하지 않는다.
    # 편집 가능한 원본에서는 파일만 바뀔 수도 있어 종전대로 재고를 확인한다.
    visible = installed_action_visible if in_generation() else self_can_run
    nodes = data.get("nodes", {})

    core_nodes = sorted(n for n, c in nodes.items() if c.get("always_on"))
    capabilities: List[Dict[str, Any]] = []
    full_proj: List[Dict[str, Any]] = []
    for node_name, node_cfg in nodes.items():
        if node_cfg.get("always_on"):
            continue  # 표준 코어 — 공통어휘 전제, 소개 불필요
        actions = node_cfg.get("actions", {}) or {}
        entries = []
        groups: Dict[str, int] = {}
        for action, cfg in actions.items():
            if not visible(node_name, action, cfg):
                continue
            entries.append(action_entry(node_name, action, cfg))
            if detail == "summary":
                group = cfg.get("group", "-")
                groups[group] = groups.get(group, 0) + 1
        if not entries:
            continue
        full_proj.extend(entries)
        cap: Dict[str, Any] = {
            "node": node_name,
            "desc": node_cfg.get("description", ""),
            "count": len(entries),
        }
        if detail == "summary":
            cap["groups"] = groups
        else:
            cap["actions"] = entries
        capabilities.append(cap)

    # hash 는 full 프로젝션 기준(사전의 지문) — detail 과 무관하게 동일해야
    # "명함이 낡았는가" 대조에 쓸 수 있다.
    canonical = json.dumps(full_proj, ensure_ascii=False, sort_keys=True)
    dictionary_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

    try:
        from runtime_utils import detect_body
        body = detect_body()
    except Exception:
        body = {"profile": "unknown"}  # detect_body 불가 시 — 포크-가드: env 직접 참조 금지

    try:
        from device_registry import self_device_id
        identity = {"device_id": self_device_id()}
    except Exception:
        identity = {}

    return {
        "kind": "indiebiz-capability-card",
        "version": 1,
        "body": body,
        "identity": identity,  # 몸-신원 앵커(현재 device_id, npub 전환 예정) — 신뢰 부여식의 키
        "standard": {
            "core_nodes": core_nodes,   # 공통어휘 — 명함에 안 싣는 부분의 선언
            "grammar": "[node:action]{params} · 파이프 >> · 병렬 & · 폴백 ??",
        },
        "dictionary_hash": dictionary_hash,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "action_count": len(full_proj),
        "capabilities": capabilities,
    }
