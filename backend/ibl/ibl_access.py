"""
ibl_access.py - IBL Node Access Control & Environment Builder

에이전트의 IBL 환경을 정의하고 접근을 제어합니다.

핵심 개념:
    에이전트 = 허용된 노드들 + 각 노드의 액션들 + 동료 에이전트들
    IBL은 에이전트가 자신의 환경을 명확히 인식할 수 있게 하는 언어.

    환경 = 노드 (ibl_nodes.yaml)
         + 동료 에이전트 노드 (같은 프로젝트의 다른 에이전트)

함수:
    resolve_allowed_nodes() : allowed_nodes → 노드 집합
    check_node_access()     : 노드 접근 가능 여부 (hard enforcement)
    build_environment()     : 에이전트 환경 프롬프트 동적 생성 (soft enforcement)
"""

import os
import json
import yaml
import logging
import re
from vocabulary_state import inventory_scope
from pathlib import Path
from typing import List, Optional, Set, Dict

logger = logging.getLogger(__name__)


# 항상 허용되는 인프라 노드 — 노드 yaml 의 `always_on: true` 플래그가 단일 소스.
# (역사: Phase 19-22 system/team → Phase 23 self/others → table 분리로 문법 계층 합류.
#  table = IBL 문법 계층(통화 변환자)이라 어떤 노드 선별에서도 꺼지면 파이프라인이 깨짐 —
#  노드 on/off 기능의 토대. 현재 always_on 노드: self, others, table)
# 레지스트리 미가용(부트스트랩/테스트) 시에만 쓰는 최후 폴백:
_ALWAYS_ALLOWED_FALLBACK = {"self", "others", "table"}


def _always_allowed() -> Set[str]:
    """ibl_nodes.yaml 에서 always_on: true 노드 집합을 읽는다 (load_nodes_raw 캐시 공유)."""
    nodes = load_nodes_raw().get("nodes") or {}
    if not nodes:
        return set(_ALWAYS_ALLOWED_FALLBACK)
    return {n for n, cfg in nodes.items()
            if isinstance(cfg, dict) and cfg.get("always_on")}


# ============ 접근 제어 ============

def resolve_allowed_nodes(allowed_nodes: Optional[List[str]]) -> Optional[Set[str]]:
    """
    agents.yaml의 allowed_nodes를 실제 노드 이름 집합으로 확장.

    Returns:
        허용된 노드 집합. None이면 모든 노드 허용.

    Examples:
        None / []           → None (제한 없음)
        ["sense"]           → {"sense", "self", "others", "table"}
        ["sense", "engines"]  → {"sense", "engines", "self", "others", "table"}
        ["limbs"]           → {"limbs", "self", "others", "table"}
    """
    if not allowed_nodes:
        return None

    groups = _load_node_groups()
    resolved = set()

    for entry in allowed_nodes:
        entry = str(entry).strip()
        if entry in groups:
            resolved.update(groups[entry])
        elif entry.startswith("info:") or entry.startswith("store:"):
            # 하위 호환: "info:legal", "store:photo" 등 → sense
            resolved.add("sense")
        elif ":" in entry and not entry.endswith(":*"):
            _, sub = entry.split(":", 1)
            resolved.add(sub)
        else:
            resolved.add(entry)

    resolved.update(_always_allowed())
    return resolved


def check_node_access(node: str, allowed: Optional[Set[str]]) -> bool:
    """노드 접근 가능 여부. allowed가 None이면 항상 True."""
    if allowed is None:
        return True
    return node in allowed


def get_denied_message(node: str, allowed: Set[str]) -> dict:
    """접근 거부 에러 메시지"""
    user_nodes = sorted(allowed - _always_allowed())
    return {
        "error": f"노드 '{node}'에 대한 접근 권한이 없습니다.",
        "allowed_nodes": user_nodes,
        "hint": "agents.yaml의 allowed_nodes에 해당 노드를 추가하세요."
    }


# ============ 환경 프롬프트 생성 ============


# 카탈로그 줄-표기 범례 — R1q+R3 인코딩(2026-07-28). 아래 render_action_line 과 한 몸.
CATALOG_LEGEND = (
    "# 표기법: '노드:액션 :: 설명' = 액션 한 줄 (호출은 [노드:액션]{...}). "
    "그 아래 들여쓴 '.op이름 설명' = 그 액션의 op (*표 = 기본 op, op 생략 시 적용; "
    "설명 없는 .op 는 이름 그대로의 동작). ⟨열: a·b⟩ = 실측 반환 열 이름 — 뒤에 붙일 "
    "filter/sort/select/compute 의 필드명은 이걸 쓴다. ⟨열: a·b | source=x: c·d⟩ 처럼 "
    "'|' 로 갈린 것은 그 파라미터에 따라 열이 달라진다는 뜻(앞자리=기본값의 열). "
    "'x=y: +c·d' = 그 변이는 기본 열에 c·d 가 더 붙는다. 끝의 … = 열이 더 있다(전체는 describe). "
    "'→ 타입' 은 선언된 결과 타입이고 그 뒤 ⟨열⟩ 이 행의 필드 이름이다. "
    "⟨키: a·b⟩ = 행 목록이 아닌 결과의 필드 이름 — `$변수.키` 로 읽는다. "
    "⟨인자: a·b·(c)⟩ = 실측 입력 인자 이름(교재·실행에서 실제 쓰인 키) — 호출의 {…} 키는 "
    "이걸 쓴다; 괄호 없음 = 거의 항상 함께 오는 인자, (괄호) = 가끔 쓰는 선택 인자. "
    "⟨동반: >>a·&b⟩ = 교재·실행에서 그 낱말 **뒤에 실제로 이어진** 낱말(관측 상위 2, "
    "`&같은액션` = 같은 액션을 파라미터만 바꿔 병렬로 접은 자리). ★안 붙은 줄은 '조합 불가'가 "
    "아니라 '관측 없음'이다 — items 를 내는 액션이면 예외 없이 `>> [table:*]` 변환자를 물릴 수 있고, "
    "동반은 처방이 아니라 흔적이라 새 조합을 막지 않는다. "
    "(dormant: 키이름) = API 키가 없어 휴면 중."
)

# 실행자는 간략판에서 호출 모양과 관측된 반환을 구분한다.
COMPACT_LEGEND = (
    "# 표기법: '[노드:액션] 설명' = 액션 한 줄(그 꼴 그대로 [노드:액션]{...} 로 호출). "
    "⟨열: a·b⟩ = 실측 반환 행의 열 이름 — 뒤에 붙일 filter/sort/select/compute 의 필드명은 이걸 쓴다. "
    "⟨키: a·b⟩ = 행 목록이 아닌 결과의 필드 이름 — `$변수.키` 로 읽는다. "
    "op 가 있는 낱말의 표기는 op 를 생략했을 때(기본 op)의 것이다. "
    "'| x=y: c·d' = 그 인자에 따라 열이 달라진다(앞자리=기본값의 열), 'x=y: +c·d' = 기본 열에 c·d 가 더 붙는다. "
    "끝의 … = 더 있다. 표기가 없는 줄은 관측이 없거나 op·자료마다 모양이 다른 낱말이다 — "
    "괄호는 인자 안내(?는 선택)이고 호출은 중괄호다. 추가 op는 설명에서 생략한 동작이다. "
    "계획의 상세 확인 지시는 먼저 이 교재와 대조한다. 인자와 반환 필드가 분명하면 바로 작성하고 "
    "불명확한 부분만 describe로 조회한다. 이름을 지어내지 않는다. 권한·승인·실제 결과 확인은 유지한다."
)

# R3: 이름이 자명한 op 는 설명을 방출하지 않는다(이름만) — 데이터(ops.values)는 그대로,
# 방출만 억제(마법책 UI 등은 계속 전체 설명을 봄). 판정 3조건: 자명 동사 어간 + 60자 이하
# + 파라미터 신호('='·'필수') 없음 — realty.query 처럼 source 열거를 실은 설명은 자동 보존.
# 근거: catalog_encoding_eval 150표본에서 R3=82.0%(R0 동률, 쌍별 5:5) — 억제 무손실.
_SELF_EVIDENT_OPS = {
    "list", "detail", "create", "delete", "update", "save", "add", "remove", "search",
    "play", "stop", "pause", "status", "scan", "refresh", "run", "open", "close", "send",
    "read", "write", "get", "set", "start", "download", "upload", "install", "uninstall",
    "enable", "disable", "clear", "cancel", "query", "info", "stats", "summary", "check",
    "test", "preview", "publish", "export", "import", "sync", "toggle", "history",
    "recent", "rename", "move", "copy", "edit", "view", "show",
}


def _op_desc_suppressible(op_name: str, op_desc: str) -> bool:
    base = op_name.split("_")[0]
    d = op_desc or ""
    return ((op_name in _SELF_EVIDENT_OPS or base in _SELF_EVIDENT_OPS)
            and len(d) <= 60 and "=" not in d and "필수" not in d)


_SHAPES_CACHE = {"mtime": None, "data": {}}


def _return_shapes() -> dict:
    """fixture 실측 반환 열(data/ibl_return_shapes.json, scripts/ibl_shape_sweep.py 산출) — mtime 캐시.

    2026-08-21: 조합의 1위 구조적 한계="뒷문장을 쓰려면 앞문장의 열 이름을 봐야 한다"(ep1325
    `where: "연도 == '2024'"` 실패 → 한 번 돌려 보고 다시 씀). 카탈로그가 열을 말하면 그 왕복이 준다.
    관측 데이터라 src yaml 이 아니라 런타임 파일에서 읽는다(세계의 명사=데이터)."""
    try:
        from runtime_utils import get_base_path
        path = get_base_path() / "data" / "ibl_return_shapes.json"
        mt = path.stat().st_mtime
    except Exception:
        return {}
    if _SHAPES_CACHE["mtime"] != mt:
        try:
            import json as _json
            _SHAPES_CACHE["data"] = _json.loads(path.read_text(encoding="utf-8")).get("shapes", {}) or {}
        except Exception:
            _SHAPES_CACHE["data"] = {}
        _SHAPES_CACHE["mtime"] = mt
    # Document content is user data, never a public observation of API fields.
    nodes = load_nodes_raw().get("nodes", {})
    return {key: value for key, value in _SHAPES_CACHE["data"].items()
            if not document_shape(key, nodes)}


def document_shape(key, nodes):
    node, _, action = key.split("#", 1)[0].split("@", 1)[0].partition(":")
    spec = nodes.get(node, {}).get("actions", {}).get(action, {})
    return spec.get("callable_contract", {}).get("adapter", {}).get("protocol") == "document-value/1"



def _variant_shapes(qualified: str) -> list:
    """`node:action@param=값` 변이 관측 — (라벨, 열) 목록 (2026-08-22, F20-1 판정).

    왜: ⟨열⟩ 색인 키는 `node:action[#op]` 인데, 반환 열이 **op 이 아니라 param 으로**
    갈리는 액션이 있다([sense:realty] source=molit/naver/zigbang — molit 은
    `아파트명·법정동·보증금·전용면적`, naver 는 `title·name·meta·price`). 그 상태의
    카탈로그는 *한 변이의 열을 전부인 양* 말한다 — 구조적 거짓말이고, 뒷문장
    (`>> [table:compute]`)이 없는 필드를 고르고 죽는 원인이 된다(20회차 F20-1 최소재현).
    열 이름 정규화(=몸이 세계에 이름 붙이기)는 기각하고 색인 키를 변이 축까지 넓혔다."""
    shapes = _return_shapes()
    prefix = f"{qualified}@"
    out = []
    for k in sorted(shapes):
        if k.startswith(prefix):
            keys = (shapes[k] or {}).get("keys") or []
            if keys:
                out.append((k[len(prefix):], keys))
    return out


def _shown_keys(keys: list, more=None) -> str:
    """표시 폭(8)까지의 열 — 잘랐으면 끝에 … 를 붙인다. 표시가 없으면 잘린 목록이 전체로 읽혀
    모델이 9번째 뒤의 열을 '없는 열'로 여기거나 지어낸다(2026-12-10)."""
    return "·".join(keys[:8]) + ("…" if len(keys) > 8 or more else "")


def _variant_part(label: str, keys: list, base: list) -> str:
    """변이 한 칸. 기본 열을 다 가진 변이는 더해지는 열만 `+a·b` 로 적고, 더해지는 것이 없으면 적지 않는다 —
    앞 8칸이 같은 변이를 통째로 되풀이하면 그 변이를 가르는 열(9번째 뒤)이 폭에 가려 보이지 않는다."""
    if base and all(k in keys for k in base):
        extra = [k for k in keys if k not in base]
        return f"{label}: +" + _shown_keys(extra) if extra else ""
    return f"{label}: " + _shown_keys(keys)


def _base_shape(shapes: dict, qualified: str, default):
    """액션 줄(기본 op 의 자리)의 관측. 기본 op 를 짚은 관측이 있으면 op 를 모르는 실사용 합집합보다 그것이 먼저다."""
    ent = shapes.get(qualified)
    named = shapes.get(f"{qualified}#{default}") if default else None
    return named if named and (not ent or ent.get("source") == "usage") else ent


def _shape_suffix(qualified: str, op: str = None, ops: dict = None, skip_scalar: bool = False,
                  own: bool = False) -> str:
    """'⟨열: a·b·c⟩' — 액션 줄엔 기본 op(또는 op 없는 fixture)의 열, op 줄엔 그 op 의 열(액션 열과 다를 때만).

    변이가 선언된 액션은 '⟨열: 기본열 | source=naver: 열…⟩' 로 병기한다(F20-1).
    라벨 없는 앞자리 = 기본값의 열. skip_scalar = 선언 계약이 봉투 필드를 이미 이름으로 적은 낱말 —
    같은 이름을 ⟨키⟩ 로 되풀이하지 않는다(행의 ⟨열⟩ 은 선언이 말하지 못하므로 그대로 붙인다).
    own = 열을 데이터가 정하는 낱말(columns_from: data)의 op 줄 — 액션 줄이 열을 말하지 않으므로
    기본 op 도 제 줄에 제 열을 적는다."""
    shapes = _return_shapes()
    if not shapes:
        return ""
    variants = []
    default = (ops or {}).get("default") if isinstance(ops, dict) else None
    if op is None:
        ent = _base_shape(shapes, qualified, default)
        variants = _variant_shapes(qualified)
    elif own:
        ent = shapes.get(f"{qualified}#{op}")
        if not ent and op == default:
            # op 없이 부른 fixture 는 기본 op 의 관측이다. 실사용 합집합(source usage)은 어느 op 의 봉투인지 모른다.
            ent = shapes.get(qualified)
            if ent and ent.get("source") == "usage":
                ent = None
    else:
        ent = shapes.get(f"{qualified}#{op}")
        base = _base_shape(shapes, qualified, default)
        if ent and base and ent.get("keys") == base.get("keys"):
            return ""
    if not ent or not ent.get("keys"):
        return ""
    if skip_scalar and ent.get("kind") not in (None, "items", "table"):
        return ""
    parts = [_shown_keys(ent["keys"], ent.get("more"))]
    parts += [part for part in (_variant_part(label, keys, ent["keys"]) for label, keys in variants) if part]
    # ⟨열⟩=통화(items/table)의 열, ⟨키⟩=통화가 아닌 봉투(효과·스칼라)의 필드 — `$변수.키` 로 읽는 자리
    # (2026-09-06 F55-1). 라벨이 갈려야 모델이 ⟨키⟩를 >> 변환자의 열로 오독하지 않는다.
    label = "열" if ent.get("kind") in (None, "items", "table") else "키"
    return f" ⟨{label}: " + " | ".join(parts) + "⟩"


_PARAM_CACHE = {"mtime": None, "data": {}, "always": 0.8}


def return_shapes() -> dict:
    """공개명 — 층 밖(인지 describe 의 observed_returns)에서 읽는 관측 반환 모양. 사적 구현은 _return_shapes."""
    return _return_shapes()


def _param_shapes() -> dict:
    """교재·실행 실측 입력 인자(data/ibl_param_shapes.json, scripts/ibl_param_sweep.py 산출) — mtime 캐시.

    2026-08-23: 반환 모양(⟨열⟩)은 실측으로 구조화됐는데 **입력 모양은 아무 데도 구조로
    없었다** — 151 액션 중 params 스키마 0, 인자 의미는 target_description 산문에만 있고
    그 산문은 프롬프트에 실리지 않는다. 모델은 인자를 해마 예문에서 추측했다. 선언 스키마를
    손으로 쓰는 대신(선행 명사 스키마 금지) **쓰인 흔적**을 센다 — ⟨열⟩의 거울."""
    try:
        from runtime_utils import get_base_path
        path = get_base_path() / "data" / "ibl_param_shapes.json"
        mt = path.stat().st_mtime
    except Exception:
        return {}
    if _PARAM_CACHE["mtime"] != mt:
        try:
            import json as _json
            doc = _json.loads(path.read_text(encoding="utf-8"))
            _PARAM_CACHE["data"] = doc.get("shapes", {}) or {}
            _PARAM_CACHE["always"] = float(doc.get("always_ratio", 0.8))
        except Exception:
            _PARAM_CACHE["data"] = {}
        _PARAM_CACHE["mtime"] = mt
    return _PARAM_CACHE["data"]


def _param_suffix(qualified: str, op: str = None) -> str:
    """'⟨인자: a·b·(c)⟩' — 액션 줄엔 액션 전체의 인자, op 줄엔 그 op 의 인자(액션과 이름이 다를 때만).

    괄호 없음 = 그 액션 호출 중 always_ratio(기본 0.8) 이상 함께 온 키, (괄호) = 그 아래.
    `op` 키는 싣지 않는다 — `.op` 줄이 이미 구조로 말한다."""
    shapes = _param_shapes()
    if not shapes:
        return ""
    always = _PARAM_CACHE["always"]
    if op is None:
        ent = shapes.get(qualified)
    else:
        ent = shapes.get(f"{qualified}#{op}")
        base = shapes.get(qualified)
        if ent and base and not _op_adds_information(ent, base, always):
            return ""
    if not ent or not ent.get("keys"):
        return ""
    parts = [k if r >= always else f"({k})" for k, r in ent["keys"][:8]]
    return " ⟨인자: " + "·".join(parts) + "⟩"


_PARTNER_CACHE = {"mtime": None, "data": {}}


def _partners() -> dict:
    """교재·실행 실측 조합 파트너(data/ibl_partners.json, scripts/ibl_partner_sweep.py 산출) — mtime 캐시.

    2026-08-30: ⟨열⟩(반환)·⟨인자⟩(입력)은 관측으로 채워졌는데 **이웃만 비어 있었다** — 상시
    카탈로그 148줄에 조합 정보가 한 글자도 없어 낱말이 저마다 섬으로 제시된다. 문장이 닿는
    통로는 문법 프롬프트의 예문 29개(등장 32/148)와 회상 top-3(조합 20.1%)뿐이라 116 낱말은
    문장 안에 있는 모습을 본 적이 없다. 실측: 낱말별 '교재 조합 노출률→실행 조합률' r=0.72."""
    try:
        from runtime_utils import get_base_path
        path = get_base_path() / "data" / "ibl_partners.json"
        mt = path.stat().st_mtime
    except Exception:
        return {}
    if _PARTNER_CACHE["mtime"] != mt:
        try:
            import json as _json
            _PARTNER_CACHE["data"] = _json.loads(path.read_text(encoding="utf-8")).get("partners", {}) or {}
        except Exception:
            _PARTNER_CACHE["data"] = {}
        _PARTNER_CACHE["mtime"] = mt
    return _PARTNER_CACHE["data"]


def _partner_suffix(qualified: str) -> str:
    """'⟨동반: >>table:filter · &같은액션⟩' — 관측된 조합 파트너 상위(스윕이 top_n·min_count 로 이미 자름).

    액션 줄에만 붙인다(op 줄까지 가르면 폭 예산을 넘고 op 별 표본이 얇다). 관측이 없으면
    빈 문자열 — **없음은 '조합 불가'가 아니다**(범례가 그 규칙을 한 번 말한다)."""
    ent = _partners().get(qualified)
    if not ent or not ent.get("top"):
        return ""
    return " ⟨동반: " + " · ".join(t for t, _ in ent["top"]) + "⟩"


def _op_adds_information(ent: dict, base: dict, always: float) -> bool:
    """op 줄의 ⟨인자⟩ 는 액션 줄이 못 말한 것이 있을 때만 — 새 키가 있거나, 액션 줄에선
    (선택)이던 키가 이 op 에선 거의 항상 오는 키로 승격될 때. 그 밖엔 중복이라 카탈로그만 부푼다."""
    base_keys = {k for k, _ in base.get("keys", [])}
    base_plain = {k for k, r in base.get("keys", []) if r >= always}
    op_keys = [k for k, _ in ent.get("keys", [])[:8]]
    op_plain = {k for k, r in ent.get("keys", [])[:8] if r >= always}
    return bool(set(op_keys) - base_keys) or bool(op_plain - base_plain)


def _op_result_keys(config):
    """기본 op가 없고 공통 결과에 이름이 없을 때만 op별 선언으로 관측 합집합을 대신한다."""
    ops = config.get("ops")
    contract = config.get("callable_contract") or {}
    if (not isinstance(ops, dict) or ops.get("default") or not ops.get("values")
            or isinstance(contract.get("result"), dict)):
        return {}
    results = {}
    for variant in contract.get("variants", []):
        when, result = variant.get("when", {}), variant.get("result")
        op = when.get("op")
        if (len(when) == 1 and isinstance(op, str) and op in ops["values"]
                and isinstance(result, dict) and result):
            results[op] = _shown_keys(list(result))
    return results


def _head_shape(qualified: str, action_config: dict, declared: bool = False) -> str:
    """액션 줄(기본 op 의 자리)에 싣는 관측 결과 모양. 전체판의 두 갈래와 간략판이 같이 쓴다.

    열을 자료가 정하는 낱말(columns_from: data)의 관측 열은 그 op 의 것이다 — 액션 줄에 실으면 다른 op 의
    결과도 그 열을 가진 것으로 읽힌다(`self:script` 줄의 list 열이 run 결과로 읽힘). declared = 그 줄이
    선언 계약의 봉투 필드를 이름으로 이미 적었다 — 같은 이름을 ⟨키⟩ 로 되풀이하지 않는다."""
    ops = action_config.get("ops")
    if (action_config.get("columns_from") == "data"
            and isinstance(ops, dict) and bool(ops.get("values"))):
        return ""
    return _shape_suffix(qualified, None, ops, skip_scalar=declared)


def render_action_line(node_name: str, action_name: str, action_config, indent: str = "  ") -> str:
    """단일 액션을 완전수식 줄-표기(R1q)로 직렬화.

    형식: '노드:액션 :: 설명' + 들여쓴 '.op* 설명' 자식 줄.
    2026-07-28 XML(<action>/<op>) → 줄-표기 전환: 오프라인 선택 정확도 평가
    (2026-07-28 카탈로그 인코딩 평가, 표본 150·경량 티어)에서 완전수식 줄-표기가
    XML 과 액션 정확도 동률(82.0%, 쌍별 5:5)·op 정확도 우위(93.2% vs 88.5%)로
    카탈로그 −26% 무손실 확인. ★비수식 이름(액션명만)은 75.3%로 유의 손실
    (그룹명을 노드로 오인) — 완전수식(node:action)이 무손실의 조건이다.

    2026-05-28: ops 블록 도입(op 선택이 desc 산문 아닌 구조 정보를 보도록).
    2026-07-01 (Phase 4): dormant 표시 — 키가 없어 못 쓰는 액션은 지우지 않고
    표시만 한다(SIM 슬롯 비유). 지우면 "능력 자체가 없다"고 오판하고, 조용히
    실패만 하면 헛수고를 반복한다 — dormant 표시가 둘 다 피한다.
    """
    dormant = _dormant_reason(node_name, action_name)
    dormant_suffix = f" (dormant: {dormant})" if dormant else ""
    qualified = f"{node_name}:{action_name}"

    if not isinstance(action_config, dict):
        return f"{indent}{qualified}{dormant_suffix}"

    desc = action_config.get("description", "")
    ops = action_config.get("ops")
    # 열을 데이터가 정하는 낱말은 관측 열을 op 줄에 싣는다(액션 줄 쪽 규칙은 _head_shape).
    data_columns = (action_config.get("columns_from") == "data"
                    and isinstance(ops, dict) and bool(ops.get("values")))
    contract = action_config.get("callable_contract")
    if contract:
        import json
        required = contract.get("required", list(contract["params"]))
        params = "·".join(k if k in required else f"({k})" for k in contract["params"])
        result = json.dumps(contract["result"], ensure_ascii=False)
        # 선언 타입은 `List<Record>`·`Record` 까지만 말하고 필드 이름은 말하지 않는다. 계약을 가진 낱말은
        # 이 줄에서 관측 열·op 줄이 빠져 있었다 — 가장 많이 쓰이는 낱말(crawl·search·script)의 결과 모양이
        # 지도에 없어 뒷문장의 필드를 추측했다(2026-12-10, 한 달 모양 추측 실패 176건 중 59건).
        named = isinstance(contract["result"], dict)
        per_op = _op_result_keys(action_config)
        head = "" if per_op else _head_shape(qualified, action_config, declared=named)
        lines = [f"{indent}{qualified} :: {desc} ⟨인자: {params}⟩ → {result}{head}"
                 f" (정확한 타입·콜백은 describe){_partner_suffix(qualified)}{dormant_suffix}"]
        if isinstance(ops, dict) and ops.get("values"):
            default = ops.get("default")
            for op_name, op_desc in ops["values"].items():
                star = "*" if op_name == default else ""
                sfx = _shape_suffix(qualified, op_name, ops, skip_scalar=named or op_name in per_op, own=data_columns)
                if op_name in per_op:
                    sfx = f" ⟨키: {per_op[op_name]}⟩" + sfx
                if _op_desc_suppressible(op_name, op_desc) and not sfx:
                    lines.append(f"{indent}  .{op_name}{star}")
                else:
                    lines.append(f"{indent}  .{op_name}{star} {op_desc}{sfx}")
        return "\n".join(lines)

    lines = [f"{indent}{qualified} :: {desc}{_param_suffix(qualified)}"
             f"{_head_shape(qualified, action_config)}"
             f"{_partner_suffix(qualified)}{dormant_suffix}"]
    if isinstance(ops, dict) and ops.get("values"):
        default = ops.get("default")
        for op_name, op_desc in (ops.get("values") or {}).items():
            star = "*" if op_name == default else ""
            sfx = (_param_suffix(qualified, op_name)
                   + _shape_suffix(qualified, op_name, ops, own=data_columns))
            if _op_desc_suppressible(op_name, op_desc) and not sfx:
                lines.append(f"{indent}  .{op_name}{star}")
            else:
                lines.append(f"{indent}  .{op_name}{star} {op_desc}{sfx}")
    return "\n".join(lines)


def _teaching_ops(node, action, config):
    """회원에게 닫은 개별 op는 두 교재 모두에서 제외한다."""
    from ibl_ops import op_names
    from member_profile import entry, is_member_principal

    names = op_names(config)
    if names and is_member_principal():
        return [name for name in names if entry(node, action, op=name) is not None]
    return names


def _execution_notes(config, description, names):
    """op 이름은 선언에서 보충한다. 분기별 예시는 그 동작에만 붙인다."""
    hint = config.get("execution_hint")
    if not names:
        return _available_teaching(hint) if isinstance(hint, str) else ""
    shown = set(re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", description))
    notes, missing = [], []
    for name in names:
        text = hint.get(name) if isinstance(hint, dict) else None
        detail = _available_teaching(text) if isinstance(text, str) else ""
        if detail:
            notes.append(name + detail)
        elif name not in shown:
            missing.append(name)
    if missing:
        notes.append("추가 op " + ",".join(missing))
    return " · ".join(notes)


def render_action_brief(node, action, config):
    """실행자에게 설명, 결과 모양, 짧은 사용법과 op 이름을 한 줄로 전달한다."""
    if not isinstance(config, dict):
        return f"[{node}:{action}] {str(config)[:180]}"
    from ibl_ops import op_names, op_desc
    names = _teaching_ops(node, action, config)
    description = " ".join(str(config.get("description", "")).split())
    if len(names) != len(op_names(config)):
        # 기본 설명은 주인 전용 분기까지 열거할 수 있다.
        description = " · ".join(f"{op} {op_desc(config, op)}" for op in names)
    per_op = _op_result_keys(config)
    if len(per_op) == 1:
        op, keys = next(iter(per_op.items()))
        shape = f" ⟨키: op={op} → {keys}⟩"
    else:
        # 여러 op를 한 줄에 늘어놓거나 다른 op의 관측을 공통 계약으로 보이지 않는다.
        shape = "" if per_op else _head_shape(f"{node}:{action}", config)
    declared = (config.get("callable_contract") or {}).get("result")
    if not shape and isinstance(declared, dict) and declared:
        # 관측을 싣지 않는 낱말(열을 자료가 정하는 self:read 등)도 선언이 이름 붙인 결과 필드는 있다.
        shape = " ⟨키: " + _shown_keys(list(declared)) + "⟩"
    head = description[:220] + ("… (describe로 상세 조회)" if len(description) > 220 else "")
    notes = _execution_notes(config, head, names)
    return f"[{node}:{action}] {head}{shape}" + (f" {notes}" if notes else "")


def _available_teaching(text, *, lines=False):
    """소개 글은 이 몸에 없는 낱말을 예시로 가르치지도, 이름으로 가리키지도 않는다.

    남의 낱말을 가리키는 문장("웹은 limbs:browser.")은 그 낱말이 없으면 문장째 빠진다.
    """
    from part_references import functions, named_words, unavailable, words
    from runtime_utils import get_base_path
    if ":" not in text:
        return text
    definitions = functions(get_base_path())
    calls = words(text, definitions)
    # 호출 예시는 어디에도 없는 낱말이면 뺀다. 이름만 적은 것은 꺼졌거나 선반에 있는 낱말일 때만 뺀다.
    missing = unavailable(calls) | unavailable(named_words(text) - calls, known_only=True)
    if not missing:
        return text
    units = text.splitlines() if lines else re.split(r"(?<=[.!?])\s+", text)
    return ("\n" if lines else " ").join(
        unit for unit in units if not (named_words(unit) | words(unit, definitions)) & missing)


def action_visible(node, action, config):
    """계획·실행·상세 조회에서 같은 몸과 회원의 공개 범위를 쓴다."""
    from ibl_registry import self_can_run
    from member_profile import visible

    return (not config.get("prompt_hidden") and self_can_run(node, action, config)
            and visible(node, action, config))


@inventory_scope(pinned=True)
def planning_catalog(allowed=None, *, planning=True, expose_idioms=True):
    """이름 목록은 그대로 두고 계획·재규정에만 구분이 필요한 용도와 op를 보탠다."""
    from ibl_ops import default_op

    nodes = {n: spec for n, spec in load_nodes_raw().get("nodes", {}).items()
             if allowed is None or n in allowed}
    names, hints = [], {}
    for node, spec in nodes.items():
        for action, config in spec.get("actions", {}).items():
            if not action_visible(node, action, config):
                continue
            key = f"{node}:{action}"
            names.append(key)
            hint = config.get("planning_hint")
            if not planning or not isinstance(hint, str):
                continue
            purpose = _available_teaching(hint)
            if purpose:
                default = default_op(config)
                ops = ",".join(op + ("*" if op == default else "") for op in _teaching_ops(node, action, config))
                hints[key] = purpose + (f" (op {ops})" if ops else "")
    result = {"available_actions": names}
    if hints:
        result["action_hints"] = hints
        result["action_hint"] = ("*는 기본 op. 대상과 용도에 맞는 행동, 다음 단계에 넘길 값과 "
                                 "확인할 결과를 짚는다. 상세 조회는 불명확할 때만 권한다.")
    # 어느 일에서나 쓰는 것으로 고른 명사와 이 프로젝트의 명사(설계서 §20). 업무용 명사는 업무 가이드가 이름을 댄다.
    from noun_catalog import nouns_map
    if nouns := nouns_map(set(nodes)):
        result["available_nouns"] = nouns
    if planning and expose_idioms:
        result["available_idioms"] = idioms_map(set(nodes))
        result["idiom_hint"] = ("반복 읽기·필터·누적이 있으면 지도에서 맞는 관용구를 검토하고 "
                                "작업의 입력·출력과 의존 관계를 정리한다. "
                                "단일 작업이나 서명이 맞지 않는 경우 억지로 사용하지 않는다.")
    return result


def build_planning_environment(allowed_nodes=None, *, expose_idioms=True):
    """감독 도구가 없는 의식도 같은 계획용 사전을 읽는다."""
    catalog = planning_catalog(resolve_allowed_nodes(allowed_nodes), expose_idioms=expose_idioms)
    hints = catalog.get("action_hints", {})
    lines = ["<ibl_actions>", catalog.get("action_hint", "")]
    lines.extend(f"[{name}] {hints.get(name, '')}".rstrip() for name in catalog["available_actions"])
    lines.extend(["</ibl_actions>", catalog.get("available_nouns", ""), catalog.get("available_idioms", ""), catalog.get("idiom_hint", "")])
    return "\n".join(filter(None, lines))


@inventory_scope(pinned=True)
def build_environment(
    allowed_nodes: Optional[List[str]] = None,
    project_path: Optional[str] = None,
    agent_id: Optional[str] = None,
    allowed_set: Optional[Set[str]] = None,
    expose_idioms: bool = True,
    compact: bool = False,
) -> str:
    """
    에이전트의 IBL 환경 프롬프트를 동적 생성.

    에이전트는 이 프롬프트를 통해 자신의 환경을 인식합니다:
    1. 노드: ibl_nodes.yaml에서 허용된 노드와 액션
    2. 동료 에이전트 노드: 같은 프로젝트의 다른 에이전트 (위임 가능)

    Args:
        allowed_nodes: agents.yaml의 allowed_nodes. None/[]이면 전체 노드.
        project_path: 프로젝트 경로 (동료 에이전트 탐색용)
        agent_id: 현재 에이전트 ID (자신을 제외하기 위해)
        expose_idioms: False 면 관용구를 어디에도 소개하지 않는다(어휘 목록 병기·상시 블록 둘 다).
            노출 실험의 비노출 조건이 쓰는 스위치 — 부를 수 있는 능력은 그대로다.

    Returns:
        환경 프롬프트 문자열
    """
    nodes_data = load_nodes_raw()
    if not nodes_data:
        return ""

    # allowed_set(이미 해소된 집합)이 오면 always-allow 보강 없이 *그대로* 쓴다 —
    # 포식처럼 "정확히 이 노드만"(예: {sense, self}, others 제외)을 강제할 때.
    allowed = allowed_set if allowed_set is not None else resolve_allowed_nodes(allowed_nodes)
    nodes = nodes_data.get("nodes", {})

    # 허용된 노드만 필터링
    if allowed is not None:
        visible = {k: v for k, v in nodes.items() if k in allowed}
    else:
        visible = nodes

    if not visible:
        return ""

    parts = []

    # 12_ibl_only.md를 기본 IBL 교재로 첫머리에 삽입
    # (문법, Goal 시스템, 파이프라인 vs 에이전틱 사고 등 핵심 개념 포함)
    from runtime_utils import get_base_path
    ibl_only_path = get_base_path() / "data" / "common_prompts" / "fragments" / ("12_ibl_compact.md" if compact else "12_ibl_only.md")
    if ibl_only_path.exists():
        parts.append(_available_teaching(ibl_only_path.read_text(encoding='utf-8').strip(), lines=True))
    else:
        logger.warning("12_ibl_only.md not found, IBL 기본 교재 누락")

    # 액션 카탈로그 시작 — 12_ibl_only.md가 개념을, 여기서는 "뭐가 있는지"를 담당
    # (외곽 <ibl_actions> 래퍼는 경계 표시로 유지 — 내용은 R1q 줄-표기, 2026-07-28)
    parts.append("<ibl_actions>")

    # 환경 선언
    node_names = sorted(visible.keys())
    constraint = nodes_data.get("meta", {}).get("constraint", "")
    parts.append(COMPACT_LEGEND if compact else CATALOG_LEGEND)
    parts.append(f"# 사용 가능 노드: {', '.join(node_names)}")
    if constraint:
        parts.append(f"# 제약: {constraint}")

    # usage, pipeline, principles는 12_ibl_only.md에서 이미 커버하므로 생략

    # 잎 액션 옆에는 관용구 이름만 병기한다. 용도·호출·입력은 ibl_idioms에서 한 번 소개한다.
    anchors = _idiom_anchors(allowed) if expose_idioms else {}

    # 노드 상세
    for node_name, node_config in visible.items():
        desc = node_config.get("description", "")
        actions = node_config.get("actions", {})
        if not actions:
            continue

        parts.append(f"\n= 노드 {node_name} :: {desc}")

        # group별 그룹화 (프롬프트 가독성용). group이 없는 액션은 ungrouped.
        # 2026-05-26 cleanup: category 폴백 제거 — 모든 액션에 group 부여 완료.
        grouped = {}  # group -> [(action_name, action_config), ...]
        ungrouped = []  # [(action_name, action_config), ...]
        for action_name, action_config in actions.items():
            if not isinstance(action_config, dict):
                ungrouped.append((action_name, action_config))
                continue
            if isinstance(action_config.get("description"), str):
                action_config = {**action_config, "description": _available_teaching(action_config["description"])}
            op_values = (action_config.get("ops") or {}).get("values") if isinstance(action_config.get("ops"), dict) else None
            if isinstance(op_values, dict):
                action_config = {**action_config, "ops": {**action_config["ops"], "values": {
                    op: _available_teaching(text) if isinstance(text, str) else text for op, text in op_values.items()}}}
            if not action_visible(node_name, action_name, action_config):
                continue
            key = action_config.get("group")
            if key:
                grouped.setdefault(key, []).append((action_name, action_config))
            else:
                ungrouped.append((action_name, action_config))

        if grouped:
            for grp_name, grp_actions in grouped.items():
                parts.append(f"  [{grp_name}]")
                for action_name, action_config in grp_actions:
                    parts.append((render_action_brief if compact else render_action_line)(node_name, action_name, action_config))
                    parts.extend(anchors.get(f"{node_name}:{action_name}", ()))

        for action_name, action_config in ungrouped:
            parts.append((render_action_brief if compact else render_action_line)(node_name, action_name, action_config))
            parts.extend(anchors.get(f"{node_name}:{action_name}", ()))

    # 동료 에이전트 노드
    peers = _load_peer_agents(project_path, agent_id)
    if peers:
        parts.append("<peers>")
        for peer in peers:
            name = peer["name"]
            role = peer.get("role", "")
            parts.append(f'  <agent name="{name}" role="{role}" call=\'[others:delegate]{{agent_id: "{name}", message: "..."}}\'/>')
        parts.append("</peers>")

    # pipeline, principles, strategy_rules는 12_ibl_only.md에서 커버
    # 동료 에이전트 위임 힌트만 추가
    if peers:
        parts.append(f"  <hint>Use [others:delegate] to delegate tasks to peer agents ({len(peers)} available)</hint>")

    # Phase 26: 활성 Goal 컨텍스트 주입 (DB에서 동적 로드)
    try:
        from conversation_db import ConversationDB
        _db_path = _resolve_db_path(project_path)
        if _db_path:
            db = ConversationDB(_db_path)
            active_goals = db.list_goals(status="active")
            pending_goals = db.list_goals(status="pending")
            all_goals = (active_goals or []) + (pending_goals or [])

            if all_goals:
                parts.append("<goal_context>")
                parts.append("  <!-- 현재 진행 중인 목표. 각 라운드에서 success_condition 달성 여부를 판단하라. -->")
                for g in all_goals:
                    attrs = f'id="{g["goal_id"]}" name="{g["name"]}" status="{g["status"]}"'
                    attrs += f' round="{g["current_round"]}/{g["max_rounds"]}"'
                    attrs += f' cost="${g["cumulative_cost"]:.4f}/${g["max_cost"]:.2f}"'
                    if g.get("success_condition"):
                        attrs += f' success_condition="{g["success_condition"]}"'
                    if g.get("deadline"):
                        attrs += f' deadline="{g["deadline"]}"'
                    if g.get("every_frequency"):
                        attrs += f' every="{g["every_frequency"]}"'
                    if g.get("until_condition"):
                        attrs += f' until="{g["until_condition"]}"'
                    parts.append(f"  <goal {attrs}/>")
                parts.append("  <instruction>목표의 success_condition이 충족되었다고 판단되면 [self:goal]{op: \"status\"}로 보고하라. "
                              "비용 한도(max_cost)에 근접하면 효율적인 전략을 선택하라.</instruction>")
                parts.append("</goal_context>")
    except Exception:
        pass  # Goal DB 접근 실패 시 조용히 무시

    # Phase 26b: 현재 태스크의 시도 이력 주입 (라운드 메모리)
    try:
        from conversation_db import ConversationDB
        from thread_context import get_current_task_id
        _db_path = _resolve_db_path(project_path)
        current_task = get_current_task_id()

        if _db_path and current_task:
            db = ConversationDB(_db_path)
            history = db.get_attempt_history(current_task, limit=10)
            failed_cats = db.get_failed_categories(current_task, threshold=3)

            if history:
                parts.append("<attempt_history>")
                parts.append(f'  <!-- task_id="{current_task}" 최근 시도 이력. 같은 실수를 반복하지 마라. -->')

                if failed_cats:
                    parts.append(f'  <exhausted_categories categories="{", ".join(failed_cats)}">'
                                 f'이 범주들은 3회 이상 연속 실패했으므로 더 이상 시도하지 마라.'
                                 f'</exhausted_categories>')

                for h in reversed(history):  # 시간순 (오래된 것 먼저)
                    result_icon = "✓" if h.get("result") == "success" else "✗"
                    attrs = (f'round="{h["round_num"]}" '
                             f'category="{h["approach_category"]}" '
                             f'result="{h["result"]}"')
                    lesson_text = f' lesson="{h["lesson"]}"' if h.get("lesson") else ""
                    parts.append(f'  <attempt {attrs}{lesson_text}>{result_icon} {h["description"]}</attempt>')

                parts.append("</attempt_history>")
    except Exception:
        pass  # 시도 이력 접근 실패 시 조용히 무시

    parts.append("</ibl_actions>")

    # 관용구 상시 블록 — **어휘 층**(2026-09-07 사용자 판정 "그런 관용구는 실질적으로 어휘나 마찬가지"):
    # 여기 서는 것은 매 턴 세금을 물므로 어휘와 같은 규율을 받는다(ibl.md §8: 작업보다 느리게 자란다).
    # 그래서 ①소개에 선정된 이름만 선다(function_exposure) ②그 선정은 사람이 부정기로 고른다
    # (scripts/register_idiom.py). 선정되지 않은 등록 관용구는 이름으로 부를 수는 있으나 소개되지
    # 않는다 — 앱 버튼 같은 명시 호출의 자리다.
    from noun_catalog import nouns_map
    if nouns := nouns_map(allowed, project_path):
        parts.append(nouns)

    idioms = idioms_map(allowed) if expose_idioms else ""
    if idioms:
        parts.append(idioms)

    return "\n".join(parts)


IDIOMS_MAP_CHARS = 7000     # 이름 지도 예산(자) — 시스템 프롬프트 한 자리, 캐시되므로 왕복마다 새로 물지 않는다(2026-09-06)
IDIOMS_MAP_ROWS = 400        # 지도 후보 상한(행)
_idioms_cache = {"t": 0.0, "text": "", "key": None, "anchors": {}, "names": frozenset()}
_declared_cache: dict = {}


def _stored_signature(raw):
    """서명 문자열 → (names, known). 규약의 단일 소스는 서명 슬롯(ibl_signature_slot.parse_signature)."""
    try:
        from ibl_signature_slot import parse_signature
        return parse_signature(raw)
    except Exception:
        return ([], False)


def _spread_by_topic(rows: list, top: int) -> list:
    """①쓰인 것 먼저 ②남은 자리는 가지별 하나씩(라운드로빈) — 한 가지가 블록을 다 먹지 않게(2026-09-06).

    rows 는 이미 (사용 횟수 DESC, created_at DESC) 로 정렬돼 있다. 사용된 것은 그 순서 그대로 앞에 두고,
    미사용은 topic 을 돌며 한 건씩 뽑는다. 상시 블록은 이번 턴의 주제를 모르므로, 적어도 서로 다른 주제를
    보여 주는 것이 한 주제로 몰리는 것보다 맞을 확률이 높다."""
    used = [r for r in rows if (int(r[2] or 0) + int(r[3] or 0)) > 0]
    rest = [r for r in rows if (int(r[2] or 0) + int(r[3] or 0)) == 0]
    out = used[:top]
    if len(out) >= top:
        return out
    buckets: dict = {}
    for r in rest:
        buckets.setdefault((r[4] or "").split("/")[0], []).append(r)
    while len(out) < top and any(buckets.values()):
        for k in list(buckets):
            if not buckets[k]:
                del buckets[k]
                continue
            out.append(buckets[k].pop(0))
            if len(out) >= top:
                break
    return out


def idioms_map(allowed: Optional[Set[str]]) -> str:
    """명시 상시 관용구의 호출·용도·입력 지도(5분 캐시).

    소개에 선정된 이름(function_exposure)을 현재 활성 정의와 허용 노드에 대조하고 예산 안에서
    사용 실적·가지별로 고른다. 입력 교재는 본문 지문이 일치할 때만 싣는다. 상세 관측 필드·예제·구현은
    조회 경로(describe)에 남기고, 액션 목록에는 같은 항목의 이름만 병기한다.
    """
    import re as _re
    import time
    from common.ibl_language_tokens import CONTROL_NODES as _FN_RESERVED_NAMES
    from vocabulary_state import revision
    from runtime_utils import get_base_path
    import function_exposure
    import function_store
    # 정의 개정·검수 보류·삭제와 소개 선정의 변경이 같은 캐시를 함께 만료시킨다.
    try:
        generation = function_store.catalog()["generation"]
    except (ValueError, OSError):
        generation = None
    key = (tuple(sorted(allowed)) if allowed is not None else None, revision(), function_exposure.stamp(),
           str(function_store.storage_root()), generation)
    if _idioms_cache["text"] is not None and time.time() - _idioms_cache["t"] < 300 and _idioms_cache["key"] == key:
        return _idioms_cache["text"]
    text = ""
    anchors: dict = {}
    names: set = set()
    try:
        rows = _current_idiom_rows(function_exposure.load())
        if rows:
            # 수동 등록 교재. 몸이 바뀌면 옛 예시를 가르치지 않는다(원장/교재 드리프트).
            teaching = {}
            catalog = get_base_path() / "data" / "idioms" / "curated.json"
            if catalog.exists():
                import json
                try:
                    teaching = {e["name"]: e for e in json.loads(catalog.read_text(encoding="utf-8"))["idioms"]}
                except (ValueError, KeyError, TypeError):
                    logger.warning("관용구 교재를 읽지 못함: %s", catalog)
            current_teaching = {}
            current_catalog = get_base_path() / "data" / "idioms" / "current_call_lessons.json"
            if current_catalog.exists():
                import json
                try:
                    current_teaching = {e['name']: e for e in json.loads(current_catalog.read_text())['idioms']}
                except (ValueError, KeyError, TypeError):
                    logger.warning("현재 관용구 호출 교재를 읽지 못함: %s", current_catalog)
            kept = []
            for r in rows:
                code = r[1] or ""
                from ibl_registry import code_is_own
                from part_references import source_availability
                if not code_is_own(code) or source_availability(code)[1]:
                    continue
                # 제어문은 노드가 아니다. 파서의 예약어를 공유해야 if/repeat/def가
                # 있는 관용구도 노드 제한 환경에서 소개된다(전체 6노드 허용도 동일).
                nodes = set(_re.findall(r"\[([a-z_-]+):", code)) - _FN_RESERVED_NAMES
                if allowed is not None and not nodes <= set(allowed):
                    continue
                lesson = teaching.get(r[5], {})
                current = _current_lesson(current_teaching.get(r[5]), code)
                authored = (lesson.get("always_on") is True
                            and lesson.get("body", "").strip() == code.strip()) or bool(current)
                if not authored:
                    continue  # 사람이 쓴 교재가 현재 본문과 일치하는 관용구만 소개한다.
                kept.append(r)
            # 예산 안에서 고른다: 쓰인 것 먼저, 남은 자리는 가지별 하나씩 — 그 뒤 가지별로 모아 그린다.
            chosen, budget = [], IDIOMS_MAP_CHARS
            declared = _declared_idiom_shapes([r[5] for r in kept])
            for r in _spread_by_topic(kept, len(kept)):
                lesson = _current_lesson(current_teaching.get(r[5]), r[1])
                entry = _idiom_lines(r, lesson, authoring=True, declared=declared.get(r[5]))
                cost = sum(len(x) + 1 for x in entry)
                if cost > budget:
                    continue
                budget -= cost
                chosen.append((r, entry))
                names.add(r[5])
            groups: dict = {}
            for r, entry in chosen:
                groups.setdefault((r[4] or "").split("/")[0] or "기타", []).extend(entry)
                anchor = _anchor_action(r[1])
                if anchor:
                    anchors.setdefault(anchor, []).append(_anchor_line(r, authoring=True))
            lines = []
            for g in sorted(groups):
                lines.append(f"[{g}]")
                lines.extend(groups[g])
            if lines:
                text = ('<ibl_idioms note="[fn:이름]{인자:값}으로 호출한다. 용도·입력·반환이 맞을 때 쓴다. '
                        '연결에 적힌 인자는 >>의 앞 값으로 전달할 수 있으며 같은 인자를 중복 명시하지 않는다. '
                        'List는 값 자체, Record는 필요한 필드를 선택한다. ⟨키⟩와 행의 ⟨열⟩은 정의가 정한 이름이고 '
                        '끝의 …는 더 있다는 뜻이다. ⟨관측⟩은 실행 흔적이며 보장 계약이 아니다. '
                        '부족한 계약과 현재 정의는 describe:[&quot;fn:이름&quot;]으로 조회한다.">\n'
                        + "\n".join(lines) + "\n</ibl_idioms>")

    except Exception as e:
        logger.debug(f"[ibl_access] 관용구 블록 생략: {e}")
    _idioms_cache.update({"t": time.time(), "text": text, "key": key, "anchors": anchors,
                          "names": frozenset(names if text else ())})
    return text


def exposed_idiom_names(allowed: Optional[Set[str]]) -> frozenset:
    """상시 블록(<ibl_idioms>)에 이 허용 범위로 실제로 실린 이름들 — 예산에 잘린 것은 들지 않는다.

    이름 회상 채널이 같은 이름을 Top-k 자리에 다시 싣지 않게 하는 자(2026-09-26): 이미 매 턴 보이는
    이름이 회상 두 자리를 먹으면 상시 블록 밖의 이름은 영영 안 보인다. 관용구를 소개하지 않는 표면
    (expose_idioms=False)은 회상도 주인 기억이 닫혀 있어 이 자를 쓰지 않는다."""
    idioms_map(allowed)
    return _idioms_cache.get("names") or frozenset()


def _current_idiom_rows(selected):
    """소개에 선정된 이름 → 지금 그 이름이 가리키는 활성 정의의 행.

    행 = (용도, 본문, 성공, 실패, 가지, 이름, 반환 표시, 서명). 본문·서명·실적은 함수 원장의
    현재 판본에서만 읽는다 — 옛 본문의 실적을 새 본문에 옮기지 않는다. 쓰인 것이 앞에 온다.
    """
    import function_store
    from ibl_signature_slot import signature_of
    from capability_history import function_statistics
    from ibl_edition import pin_source
    from ibl_returns_observed import returns_display
    result = []
    if not selected:
        return result
    view = function_store.snapshot()
    for name in list(selected)[:IDIOMS_MAP_ROWS]:
        try:
            current = function_store.resolve(name, view=view)
        except (ValueError, OSError):
            continue  # 보류·격리·무효 정의는 소개하지 않는다.
        if current is None:
            continue
        stats = function_statistics(function_store.reference(current))
        source = pin_source(current['source'], 2)
        chosen = selected[name] or {}
        result.append((current.get('description') or chosen.get('when') or '', source,
                       stats['success_count'], stats['fail_count'], chosen.get('topic') or '', current['name'],
                       returns_display('', stats.get('returns_observed')), signature_of(source)))
    result.sort(key=lambda r: -(int(r[2] or 0) + int(r[3] or 0)))
    return result


def _current_lesson(lesson, source):
    """등록 입구와 같은 바깥 공백 정규화로 교재의 본문 지문을 비교한다."""
    import hashlib
    if (lesson and lesson.get('source_edition') == 2
            and lesson.get('source_sha256') == hashlib.sha256(source.strip().encode()).hexdigest()):
        return lesson
    return {}


def result_shape(contract) -> tuple:
    """함수의 결과 계약(describe_type 꼴) → (최상위 키, {목록 필드: 행의 열}, 더 있을 수 있는 자리).

    본문이 글자로 정한 것만 읽는다(2026-12-16). 12-11~12-15 실행에서 [fn:검색묶음추리기]의 queries 행에 없는
    열(source)을 고른 실패가 있었고, 교재 산문은 그 행의 query 열과 items 의 meta 열을 빠뜨리고 있었다 —
    컴파일러는 둘 다 알고 있었다. 스크립트·도구가 만든 행처럼 본문이 모르는 자리는 싣지 않는다(교재가 말한다).
    갈래(Union)는 등장 순으로 합친다. 목록 필드 이름 '' 은 결과 자체가 목록인 경우다."""
    def branches(typ):
        if not isinstance(typ, dict):
            return []
        return typ.get('alternatives') or [] if typ.get('type') == 'Union' else [typ]

    keys, rows, partial = [], {}, set()
    for alt in branches(contract):
        if alt.get('type') == 'Record':
            fields = alt.get('fields') or {}
            keys.extend(k for k in fields if k not in keys)
            if alt.get('open') or alt.get('details_omitted'):
                partial.add(None)
        elif alt.get('type') == 'List':
            fields = {'': alt}
        else:
            continue
        for name, typ in fields.items():
            for item in (branches(typ.get('item')) if isinstance(typ, dict) and typ.get('type') == 'List' else []):
                if item.get('type') != 'Record' or not item.get('fields'):
                    continue
                seen = rows.setdefault(name, [])
                seen.extend(k for k in item['fields'] if k not in seen)
                if item.get('open') or item.get('details_omitted'):
                    partial.add(name)
    return keys, rows, partial


def _declared_idiom_shapes(names) -> dict:
    """소개할 관용구 이름 → result_shape. 정의를 인자 없이 검사해 얻는다 — 실패하면 그 이름은 싣지 않는다.

    검사는 다섯 이름에 0.6초쯤 든다. 값은 정의와 어휘가 바뀔 때만 달라지므로 지도의 5분 캐시와 따로 붙든다."""
    out = {}
    try:
        import function_store
        from ibl_v2_store import describe_in_view
        from vocabulary_state import revision
        key = (tuple(names), revision(), function_store.catalog()["generation"], str(function_store.storage_root()))
        if _declared_cache.get("key") == key:
            return _declared_cache["value"]
        with function_store.using(function_store.snapshot()):
            describe = describe_in_view()
            for name in names:
                try:
                    contract = (describe(name).get('callable_contract') or {}).get('result_contract')
                except Exception as exc:
                    logger.debug("[ibl_access] 관용구 결과 계약 생략 %s: %s", name, exc)
                    continue
                keys, rows, partial = result_shape(contract)
                if keys or rows:
                    out[name] = (keys, rows, partial)
        _declared_cache.update(key=key, value=out)
    except Exception as exc:
        logger.debug("[ibl_access] 관용구 결과 계약 생략: %s", exc)
    return out


def _idiom_anchors(allowed: Optional[Set[str]]) -> dict:
    """어휘 목록 병기용 — `node:action` → 그 잎 액션 줄 아래 설 관용구 한 줄들. 상시 블록과 같은 행·같은 캐시."""
    idioms_map(allowed)
    return dict(_idioms_cache.get("anchors") or {})


def _anchor_action(code: str) -> str:
    """몸의 **마지막 잎 액션**(결과를 내는 낱말) — 관용구가 어느 낱말 옆에 서는지는 몸이 정한다."""
    import re as _re
    from common.ibl_language_tokens import CONTROL_NODES as _FN_RESERVED_NAMES
    last = ""
    for node, act in _re.findall(r'\[([a-z_]+):\s*([a-z_]+)', code or ""):
        if node in _FN_RESERVED_NAMES or node in ("fn", "noun"):
            continue
        last = f"{node}:{act}"
    return last


def _anchor_line(r, authoring=False) -> str:
    """액션 옆 발견 단서만 남긴다. 호출·용도·반환은 ibl_idioms에 한 번 싣는다."""
    return f"    ↳ 관용구 [fn:{r[5]}] (호출·용도: ibl_idioms)"


def _pipe_input_note(code: str) -> str:
    return _authoring_pipe_note(code)


def _authoring_pipe_note(code, *, compact=False):
    from ibl_v2_parser import parse
    from ibl_v2_ir import Fault
    try:
        node = parse(code).data['statements'][0]
        params = list(node.data.get('params', {})) if node.kind == 'def' else []
        if not params:
            return ''
        return f"앞 값 → {params[0]}" + ("" if compact else " (같은 인자 동시 명시 금지)")
    except (Fault, IndexError):
        return ''


def _idiom_lines(r, lesson=None, authoring=False, declared=None) -> List[str]:
    """호출·용도·파이프 자리와 현재 입력 교재만 소개한다. 상세 교재는 조회로 남긴다.

    declared = result_shape 의 값. 본문이 정한 결과 키와 목록 필드의 행 열은 관측 표지 대신 그대로 싣는다."""
    import re

    intent, code, _sc, _fc, _topic, alias, returns, signature = r
    names, known = _stored_signature(signature)
    keys, rows, partial = declared or ([], {}, set())
    if known:
        # 관측 필드 전체는 describe에 남긴다. List/Record 모양과 관측임은 보존한다.
        shape = re.sub(r"⟨관측: [^⟩]*⟩", "⟨관측⟩", returns or "")
        if keys:
            shape = "Record⟨키: " + _shown_keys(keys, None in partial) + "⟩"
        elif '' in rows:
            shape = "List<Record⟨열: " + _shown_keys(rows[''], '' in partial) + "⟩>"
        args = ", ".join(f'{name}: "…"' for name in names)
        call = f"- [fn:{alias}]{{{args}}}" + (f" → {shape}" if shape else "")
    else:
        call = f"- [fn:{alias}] — 서명 미상, describe로 인자 확인"
    out = [call, f"  언제: {(intent or '').strip()[:150]}"]
    pipe = _authoring_pipe_note(code, compact=True)
    if pipe:
        out.append(f"  연결: {pipe}")
    listed = [f"{name}⟨열: {_shown_keys(cols, name in partial)}⟩" for name, cols in rows.items() if name][:4]
    if known and listed:
        out.append("  행: " + " · ".join(listed))
    if lesson:
        out.append(f"  입력: {lesson['inputs']}")
    return out


def _skeleton(code: str) -> str:
    """몸 → 골격 한 줄(`grep → take → each{read}` 꼴). 파생물이므로 저장하지 않는다."""
    import re as _re
    heads = []
    # 제어 블록([repeat:]·[if:]·[try])도 골격이다 — 액션만 세면 "무엇이 도는가" 의 절반이 빠진다
    # (실측: 띄우고기다리기가 `self:script` 한 낱말로 줄어 기다림이 사라졌다).
    for m in _re.finditer(r'\[([a-z_]+):\s*([a-z_]+)?|\[(try)\]', code or ""):
        if m.group(3):
            heads.append("try")
            continue
        node, act = m.group(1), m.group(2)
        if node in ("fn", "noun"):
            continue
        if node in ("repeat", "if", "else", "case", "goal", "def", "on_error"):
            heads.append(node)
            continue
        if not act:
            continue
        heads.append(act if node == "table" else f"{node}:{act}")
    if not heads:
        return ""
    seen, out = set(), []
    for h in heads:                      # 이어진 같은 액션은 한 번만 — 골격은 모양이지 횟수가 아니다
        if out and out[-1] == h:
            continue
        out.append(h)
    return " → ".join(out[:8]) + (" …" if len(out) > 8 else "")


# ============ 내부 함수 ============

_node_groups_cache = None
_nodes_data_cache = None
_package_meta_cache = None


def invalidate_nodes_cache():
    """ibl_nodes.yaml 재빌드 후 노드/그룹/능력메타 캐시를 비운다.

    액션 추가·제거·op 변경(build_ibl_nodes.py 결과)을 backend 재시작 없이 반영하기 위해
    /packages/reload 경로에서 호출된다.
    """
    global _nodes_data_cache, _node_groups_cache, _package_meta_cache
    _nodes_data_cache = None
    _node_groups_cache = None
    _package_meta_cache = None
    # 관용구 지도·잎 액션 병기도 같은 환경의 일부다. 명시 reload 뒤 5분간 옛 지도를 보지 않는다.
    _idioms_cache.update({"t": 0.0, "text": None, "key": None, "anchors": {}})

    # node_registry 도 같은 ibl_nodes.yaml 을 자기 캐시(_node_cache·_typed_node_cache)에
    # 물고 있다. 그쪽 무효화 함수는 정의만 있고 호출자가 0이었다(2026-08-18 발견) —
    # 그래서 재빌드 후에도 list_nodes() 소비처(인지 라우팅·node_summary·/nodes API)는
    # 기동 시점 스냅샷을 프로세스 수명 내내 봤다. 무효화의 단일 진입점이 이 함수이므로
    # 여기서 위임한다(층 방향 ibl → datastore, 정방향).
    try:
        from node_registry import invalidate_node_cache
        invalidate_node_cache()
    except Exception as e:
        raise RuntimeError(f"node_registry 캐시 무효화 실패: {e}") from e


def load_package_meta() -> dict:
    """data/package_meta.json 로드 (캐시) — Phase 4, needs_key/weight/locale + action_owner.

    파일이 없거나 파싱 실패하면 빈 dict(관용 — 활성 필터가 통째로 죽지 않고 그냥
    전부-노출로 안전 착지, 부재-패키지 관용과 같은 철학).
    """
    global _package_meta_cache
    if _package_meta_cache is not None:
        return _package_meta_cache
    from runtime_utils import get_base_path
    path = get_base_path() / "data" / "package_meta.json"
    if not path.is_file():
        _package_meta_cache = {}
        return _package_meta_cache
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        from vocabulary_state import inventory
        data.setdefault("action_owner", {}).update(inventory()["actions"])
        _package_meta_cache = data
    except Exception:
        _package_meta_cache = {}
    return _package_meta_cache


def _dormant_reason(node_name: str, action_name: str) -> Optional[str]:
    """이 액션이 dormant(설치는 됐지만 키가 없어 못 씀)인지 판정.

    Returns: dormant면 사람이 읽을 사유 문자열(누락 env var 나열), 아니면 None.
    부재-패키지 관용과 같은 결 — 액션을 카탈로그에서 지우지 않고 *왜 못 쓰는지*를
    보여준다(SIM 슬롯 비유, 임시방편 아님. docs/CAPABILITY_SELF_CONTAINMENT_PLAN.md Phase 4).
    """
    meta = load_package_meta()
    owner = meta.get("action_owner", {}).get(f"{node_name}:{action_name}")
    if not owner:
        return None
    needs_key = meta.get("packages", {}).get(owner, {}).get("needs_key") or []
    missing = [k for k in needs_key if not os.environ.get(k)]
    if not missing:
        return None
    return f"{owner} 패키지에 필요한 키 없음: {', '.join(missing)}"


def _load_peer_agents(project_path: Optional[str], agent_id: Optional[str]) -> List[Dict]:
    """
    같은 프로젝트의 다른 에이전트 목록 로드.

    에이전트는 동료 에이전트를 인식하여 [others:delegate]로 위임할 수 있다.
    자기 자신은 제외한다.

    Args:
        project_path: 프로젝트 경로
        agent_id: 현재 에이전트 ID (제외용)

    Returns:
        동료 에이전트 정보 리스트: [{name, role, id}, ...]
    """
    if not project_path:
        return []

    agents_file = Path(project_path) / "agents.yaml"
    if not agents_file.exists():
        return []

    try:
        with open(agents_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as e:
        # ★깨진 명부를 [] 로 눙치면 "동료가 없다"가 되어 위임 자체가 사라진다.
        # 파일이 없는 경우(위의 exists 검사)와 구별한다. 2026-08-22.
        raise RuntimeError(
            f"동료 명부가 깨졌습니다 — {agents_file} 를 읽을 수 없습니다: {e}"
        ) from e

    agents = data.get("agents", [])
    peers = []

    for agent in agents:
        aid = agent.get("id", "")
        # 자기 자신 제외, 비활성 에이전트 제외
        if aid == agent_id:
            continue
        if not agent.get("active", True):
            continue

        peers.append({
            "id": aid,
            "name": agent.get("name", aid),
            "role": agent.get("role", agent.get("role_description", "")),
        })

    return peers


def _get_nodes_path():
    """Raw and installed catalogs share the worker's publication-aware path."""
    from ibl_registry import vocabulary_path as catalog_path
    return catalog_path()


def load_nodes_raw() -> dict:
    """ibl_nodes.yaml 전체 로드 (캐시)"""
    global _nodes_data_cache, _nodes_data_path
    from edition_parts import load_catalog, overlay_path
    path = _get_nodes_path()
    try:
        base_stamp = path.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    overlay = overlay_path()
    try:
        overlay_stamp = overlay.stat().st_mtime_ns
    except FileNotFoundError:
        overlay_stamp = None
    key = (str(path), base_stamp, str(overlay), overlay_stamp)
    if _nodes_data_cache is not None and globals().get('_nodes_data_path') == key:
        return _nodes_data_cache
    try:
        data = load_catalog(path)
    except Exception as e:
        # ★깨진 어휘 파일을 {} 로 눙치면 낱말 전부가 "없는 낱말"이 되고,
        # 환경 프롬프트가 빈 문자열이 되어 에이전트가 몸 없이 조용히 돈다
        # (build_environment_prompt: `if not nodes_data: return ""`). 2026-08-22.
        raise RuntimeError(
            f"어휘 원장이 깨졌습니다 — {path} 를 읽을 수 없습니다: {e}\n"
            f"→ 빌드 중이었다면 잠시 후 재시도, 아니면 "
            f"`python3 scripts/build_ibl_nodes.py` 로 재생성하세요."
        ) from e
    _nodes_data_cache = data
    _nodes_data_path = key
    return data


def _load_node_groups() -> dict:
    """nodes: 섹션에서 그룹 매핑 로드 (캐시)

    하위 호환:
      - "info:*", "store:*" 등 그룹 접두어 → resolve_allowed_nodes에서 처리
      - 6-노드 체계: sense, self, limbs, others, engines, table
    """
    # 2026-08-05 정리: 어떤 노드도 type: 을 선언하지 않아 옛 ntype 루프(store/exec/output
    # 매핑)는 한 번도 실행되지 않는 죽은 가지였고, exec→fs·output→output 은 존재하지
    # 않는 노드를 가리켰다. 오늘의 실제 산출( info:* → sense 하나 )을 정적으로 고정.
    # store:/info: 접두 개별 항목은 resolve_allowed_nodes 의 startswith 분기가 처리.
    global _node_groups_cache
    if _node_groups_cache is not None:
        return _node_groups_cache
    _node_groups_cache = {"info:*": ["sense"]}
    return _node_groups_cache


def _resolve_db_path(project_path: Optional[str]) -> Optional[str]:
    """프로젝트 경로에서 conversations.db 경로를 찾는다."""
    if project_path:
        db_file = Path(project_path) / "conversations.db"
        if db_file.exists():
            return str(db_file)
    # 환경변수에서 기본 경로 시도
    from runtime_utils import get_base_path
    base = get_base_path()
    default_db = base / "conversations.db"
    if default_db.exists():
        return str(default_db)
    return None

# (2026-08-05) 옛 invalidate_cache() 는 삭제 — invalidate_nodes_cache() 와 중복이면서
# _package_meta_cache 를 빠뜨린 불완전판이었고 호출처도 0이었다(감사 D19).
# 캐시 무효화의 단일 진입점은 invalidate_nodes_cache().
