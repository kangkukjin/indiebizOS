"""
tool_loader.py - 도구 패키지 로딩 및 캐싱
IndieBiz OS Core

도구 패키지의 동적 로딩, 캐싱, 매핑을 담당
"""

import json
import threading
import time
import importlib.util
from pathlib import Path
from typing import Dict, List, Any, Optional

from result_read_contract import read_result_schema
from vocabulary_state import (LOCK, active_paths, inventory, inventory_scope,
                              package_path, require_tool_active)


# 패키지 ID -> 핸들러 모듈 캐시 (같은 패키지의 도구들이 모듈 인스턴스를 공유)
_package_handlers_cache: Dict[str, Any] = {}
# 패키지 ID -> handler.py mtime (로드 시점) — handler.py 편집의 자동 무효화용.
# ★왜 (2026-09-01): mtime 무효화가 tool.json 에만 걸려 있어, handler.py 만 고치면
# /packages/reload 나 재기동 전까지 메모리에 옛 모듈이 그대로 남았다(조용한 부정합).
# tool.json 의 기존 패턴(_scan_tool_json_mtimes)을 handler.py 로 확장한 것.
# 이 mtime 무효화는 handler.py만 본다. 운영 워커는 봉인 세대에서 돌므로 패키지 코드는 세대 교체로만 바뀐다.
_package_handler_mtimes: Dict[str, float] = {}
# 도구 이름 -> 패키지 ID 매핑
_tool_to_package_map: Dict[str, str] = {}
# 매핑 입력의 검증된 재고·활성 원장 스냅샷. 파일 stat은 inventory가 소유한다.
_tool_map_source = None
# 전체 도구 정의 캐시
_all_tools_cache: List[Dict] = []
_all_tools_cache_time: float = 0
_all_tools_cache_mtimes: Dict[str, float] = {}
# agents.yaml 캐시 (project_path -> (캐시시간, 데이터))
_agents_yaml_cache: Dict[str, tuple] = {}
_CACHE_TTL: float = 60.0  # 60초 캐시 (mtime 변화 없을 때 상한)


def get_base_path() -> Path:
    """기본 경로 반환 (프로덕션: 환경변수, 개발: 상위 폴더)"""
    import os
    env_path = os.environ.get("INDIEBIZ_BASE_PATH")
    if env_path:
        return Path(env_path)
    return Path(__file__).parent.parent.parent


def get_tools_path() -> Path:
    """설치된 도구 패키지 경로 반환"""
    from runtime_utils import get_installed_packages_root
    return get_installed_packages_root() / "tools"


def _scan_tool_json_mtimes() -> Dict[str, float]:
    """현재 모든 tool.json의 mtime 스냅샷.

    캐시 무효화 트리거 용도. 패키지 추가/삭제/수정 모두 감지.
    """
    tools_path = get_tools_path()
    out: Dict[str, float] = {}
    if not tools_path.exists():
        return out
    for pkg_dir in active_paths(get_base_path()):
        if not pkg_dir.is_dir() or pkg_dir.name.startswith('.'):
            continue
        tj = pkg_dir / "tool.json"
        if tj.exists():
            try:
                out[pkg_dir.name] = tj.stat().st_mtime
            except OSError:
                pass
    return out


@inventory_scope()
def build_tool_package_map(force: bool = False) -> Dict[str, str]:
    """재고·선택 판본이 바뀌었을 때만 활성 도구의 매핑을 원자적으로 교체한다."""
    # active_paths도 vocabulary_state의 현재 공급자로 선택을 읽는다. import 시점의
    # 별칭을 캐시 기준에만 붙들면 임시 선택으로 만든 매핑을 원래 선택의 결과로 저장한다.
    from vocabulary_state import read_state
    global _tool_to_package_map, _tool_map_source
    with LOCK:
        root = get_base_path()
        source = (inventory(root), read_state(root))
        if not force and _tool_map_source is not None and all(
                left is right for left, right in zip(source, _tool_map_source)):
            return _tool_to_package_map
        mapping = {}
        for pkg_dir in active_paths(root):
            tool_json = pkg_dir / "tool.json"
            if not tool_json.exists():
                continue
            try:
                definition = json.loads(tool_json.read_text(encoding='utf-8'))
                for tool in _extract_tools_from_definition(definition):
                    mapping[tool["name"]] = pkg_dir.name
            except Exception as e:
                print(f"[도구 매핑 실패] {pkg_dir.name}: {e}")
        _tool_to_package_map = mapping
        _tool_map_source = source
        return mapping


def build_execute_ibl_tool(allowed_nodes: Optional[List[str]] = None) -> Optional[dict]:
    """ibl_nodes.yaml에서 execute_ibl 도구 정의를 동적 생성.

    tool.json에 하드코딩하지 않고 ibl_nodes.yaml을 단일 진실 소스로 사용.
    노드가 추가/삭제되면 자동 반영됨.

    Args:
        allowed_nodes: agents.yaml의 allowed_nodes 설정.
                       None/[]이면 모든 노드 포함.
                       지정 시 해당 노드만 description/enum에 포함.
    """
    import yaml
    from ibl_v2_runtime import Budget

    from runtime_utils import get_vocabulary_path
    yaml_path = get_vocabulary_path()
    if not yaml_path.exists():
        return None

    from ibl_registry import load_nodes_installed
    data = load_nodes_installed()

    all_nodes = data.get("nodes", {})

    # --- allowed_nodes 필터링 (ibl_access.resolve_allowed_nodes와 동일 로직 활용) ---
    if allowed_nodes:
        try:
            from ibl_access import resolve_allowed_nodes
            allowed_set = resolve_allowed_nodes(allowed_nodes)
        except ImportError:
            allowed_set = None
    else:
        allowed_set = None  # None = 모든 노드 허용

    if allowed_set is not None:
        nodes = {k: v for k, v in all_nodes.items() if k in allowed_set}
    else:
        nodes = all_nodes

    # --- 노드 이름만 수집 (enum용) ---
    node_names = sorted(nodes.keys())

    # --- description: IBL 코드 기반 실행 ---
    node_list = ', '.join(node_names)
    description = (
        f"현재 IBL로 새 코드를 실행합니다. 주 교재: ibl_composition.md. "
        f"사용 가능한 노드: {node_list}. "
        f"액션 계약은 describe=[node:action]으로 조회. code를 함께 주면 조회 성공 후 한 번 실행하고 descriptions를 덧붙임. 저장된 원문은 code 없이 read_result로 회수."
    )

    return {
        "name": "execute_ibl",
        "execution": {"protocol": "ibl-program/2"},
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": {
                "edition": {"type": "integer", "enum": [2], "default": 2,
                            "description": "원문 형식은 edition:2입니다."},
                "attention": {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "object"}]}, "maxItems": 8,
                              "description": '작업 전제를 직접 조회하고 단계마다 선택. 생략 시 유지(기본 결과 근거), [] 해제. 액션명 또는 {action,match:{id},fields:["time"],before:["self:write"]}로 변경 시 멈출 쓰기 지정. 읽기 전용 후보 재선별 rows,where는 task_receipts.md 참고.'},
                "composition": {"type": "string", "enum": ["ibl-composition/1"], "description": "병렬 가지 전체의 읽기/쓰기 독립성을 실행 전에 확보합니다. 미선언·미지 자원도 순서를 명시해야 합니다."},
                "completion": {"type": "array", "items": {"type": "object"}, "description": "명시 완료 의무 [{id,predicate,sources:[{action,targets}],required?,scope?}]. scope는 출력 필드/인덱스 경로이며 지정 시 predicate의 $value는 그 부분 값입니다. 순수 판정과 부분별 값/제어 근거를 사용하고 source_complete 감사 이력과 구분합니다."},
                "repair": {"type": "object", "description": "동일 실행의 순수 후미 수리. 먼저 check:true와 {run_id}, 실행은 {run_id,plan_hash:검사결과}. 앞 효과·입력·권한·구현 변경과 불명 효과는 거절합니다."},
                "function_refs": {"type": "array", "items": {"type": "object"}, "description": "판본 고정 실행: function_id/revision/name/edition 참조의 전이 의존 전체 목록. 생략하면 현재 정의, resume은 원 실행 판본."},
                "value_protocols": {"type": "array", "items": {"type": "string", "enum": ["ibl-value/1", "ibl-value/2", "ibl-value/3"]}, "description": "소비 가능한 값 프로토콜. 생략하면 모두 지원. 외부 객체 참조는 /2이며 실행 종료 때 만료."},
                "inputs": {"type": "object", "description": "명시 이름→값. result_ref.input_args를 그대로 사용 가능. 예: {입력:{\"$ref\":\"결과 id\"}}와 code의 $입력. $ref는 inputs 자체가 아닌 이름의 값 자리. path 생략=최종 값, path 지정=원 봉투의 키·인덱스. 이전 턴 변수 자동 주입 없음."},
                "check": {"type": "boolean", "description": "실행 없이 같은 컴파일러로 검사. 통과하면 execute_args 그대로 호출하여 원문·inputs·budget을 재사용. 바꿀 인자만 명시하면 그 인자 전체를 교체."},
                "code_edits": {"type": "array", "items": {"type": "object"}, "description": "code가 $checked:… 또는 거절 응답의 revise_args.code($rejected:…)일 때 그 원문에 적용할 조각 치환 [{old, new, all?}]. old는 원문에 정확히 한 번 나오는 글(여러 곳이면 all:true). 고칠 때 원문 전체를 다시 적지 않는다."},
                "code": {
                    "type": "string",
                    "description": (
                        '명시 값·함수 문법. [def:두배]($x){return $x*2}; [fn:두배]{x:3}. '
                        '목록 >> [table:each]{parallel:4}{return $it}는 순서 보존 반복. '
                        '검색: $r=[sense:search]{query:"AI"}; return $r.items. '
                        '조건 필터: $rows >> [table:filter]{where:($r)=>$r.score>=5}. '
                        '문자열 결합은 join(구분자, 문자열목록). '
                        '보간은 f"${$이름}"이며 f"{$이름}"은 글자 그대로다. '
                        'each 결과는 $rows에 받아 join("\\n",$rows); $it는 each 본문 안에서만 쓴다. '
                        '변수는 한 프로그램의 값이며 외부 입력은 inputs. 반환은 value.'
                    )
                },
                "resume": {"type": "object", "description": "현재 IBL은 반환된 {run_id}와 동일 code·inputs로 재개. 완료 영수증을 재사용하며 결과 불명 외부 작업은 재실행하지 않는다. 기존 저장 코드의 재개 인자도 보존."},
                "reuse": {"type": "object", "description": "앞 실행 {run_id, models?:Bool}의 같은 낱말·인자 읽기를 다음 프로그램에서도 쓴다. continuation.read_sources와 검사 시 read_candidate를 보고 이전 시점으로 충분할 때만 reuse_args를 합친다. 최신 조회·재확인은 reuse 없이. already_read는 재조회 건수다. 입력·구현·설정 변경 시 새로 실행. 선언된 모델도 재사용하며 models:false면 새로 판단. 쓰기는 반복 실행하며 resume과 병용 불가."},
                "budget": {"type": "object", "description": (
                    f"판본 2 실행 예산: steps 기본 {Budget.steps}(최대 {Budget.REQUEST_LIMITS['steps']}), "
                    f"rows 기본 {Budget.rows}(최대 {Budget.REQUEST_LIMITS['rows']}). 양의 정수. "
                    "예산의 20% 이상 쓴 실행은 usage.steps_by_line에 비싼 줄 표시(전문은 read_result path [\"usage\"]). 생략한 차원은 기본값.")},
                "describe": {"type": "array", "items": {"type": "string"}, "maxItems": 6,
                             "description": "액션 이름 1~6개의 계약 조회. code가 비면 조회만, 있으면 조회 성공 후 한 번 실행하고 descriptions를 반환."},
                "read_result": read_result_schema(),
            },
            "required": ["code"]
        }
    }


def load_tool_schema(tool_name: str) -> Optional[dict]:
    """도구 스키마(input_schema 포함) 반환 (Phase 17)

    execute_ibl은 ibl_nodes.yaml에서 동적 생성.
    나머지는 tool.json에서 로드.
    """
    # execute_ibl은 동적 생성 (ibl_nodes.yaml 기반)
    if tool_name == "execute_ibl":
        return build_execute_ibl_tool()

    pkg_map = build_tool_package_map()
    pkg_name = pkg_map.get(tool_name)
    if not pkg_name:
        return None

    tool_json_path = package_path(pkg_name) / "tool.json"
    if not tool_json_path.exists():
        return None

    try:
        tool_def = json.loads(tool_json_path.read_text(encoding='utf-8'))
    except Exception as e:
        # ★깨진 tool.json 을 None(="그런 도구 없음")으로 눙치지 않는다 — 패키지의
        # 액션 전체가 조용히 사라진다. 파일 부재(위의 exists 검사)와 구별한다. 2026-08-22.
        raise RuntimeError(
            f"도구 정의가 깨졌습니다 — {tool_json_path} 를 읽을 수 없습니다: {e}"
        ) from e

    # {"tools": [...]} 형식
    if isinstance(tool_def, dict) and "tools" in tool_def:
        for t in tool_def["tools"] or []:
            if isinstance(t, dict) and t.get("name") == tool_name:
                return t
    # 단일 도구
    elif isinstance(tool_def, dict) and tool_def.get("name") == tool_name:
        return tool_def
    return None  # 파일은 멀쩡한데 이 이름이 없다 = 진짜 없음


def _invalidate_stale_handler(package_id: str) -> bool:
    """handler.py 변경·소실이면 다음 취득의 캐시를 비운다. 진행 호출은 보존한다."""
    try:
        mtime = (package_path(package_id) / "handler.py").stat().st_mtime
    except FileNotFoundError:
        _package_handlers_cache.pop(package_id, None)
        _package_handler_mtimes.pop(package_id, None)
        return True
    if _package_handler_mtimes.get(package_id) == mtime:
        return False
    if package_id not in _package_handlers_cache:
        _package_handler_mtimes[package_id] = mtime   # 기록만 낡음 — 비울 캐시가 없다
        return False
    _package_handlers_cache.pop(package_id, None)
    _package_handler_mtimes.pop(package_id, None)
    print(f"[도구 핸들러 무효화] {package_id}: handler.py 변경 감지 — 다음 호출이 재로드")
    return True


_handler_locks: Dict[str, Any] = {}
_handler_locks_guard = threading.Lock()


def _handler_lock(package_id: str):
    """패키지별 찬 로드 잠금. 같은 패키지를 두 스레드가 동시에 처음 부르면 모듈이 둘 생겨 상태가 갈린다.
    재진입 잠금이다 — handler 를 싣는 도중 같은 패키지의 다른 도구를 다시 물어도 멈추지 않는다."""
    with _handler_locks_guard:
        lock = _handler_locks.get(package_id)
        if lock is None:
            lock = _handler_locks[package_id] = threading.RLock()
        return lock


@inventory_scope()
def load_tool_handler(tool_name: str) -> Optional[Any]:
    """
    도구 핸들러를 동적으로 로드

    같은 패키지의 도구들은 하나의 모듈 인스턴스를 공유합니다.
    (예: browser_navigate와 browser_snapshot은 같은 handler.py 모듈을 공유)

    Args:
        tool_name: 도구 이름

    Returns:
        핸들러 모듈 또는 None
    """
    # 현재 매핑을 확인한 뒤 패키지 참조를 취득한다. 옛 도구 별칭으로 우회하지 않는다.
    mapping = build_tool_package_map()
    require_tool_active(tool_name)

    # 패키지 ID 찾기
    package_id = mapping.get(tool_name)
    if not package_id:
        return None

    with _handler_lock(package_id):
        return _load_package_handler(tool_name, package_id)


def _load_package_handler(tool_name: str, package_id: str) -> Optional[Any]:
    # 같은 패키지의 다른 도구가 이미 로드했으면 그 모듈 인스턴스를 재사용
    module = _package_handlers_cache.get(package_id)
    if module is not None and not _invalidate_stale_handler(package_id):
        print(f"[도구 핸들러 재사용] {tool_name} <- {package_id} (공유 모듈)")
        return module

    # handler.py 경로
    handler_path = package_path(package_id) / "handler.py"

    libraries = handler_path.parent / ".libraries"
    if libraries.is_dir():
        import sys
        if str(libraries) not in sys.path:
            sys.path.append(str(libraries))

    if not handler_path.exists():
        print(f"[도구 핸들러 없음] {tool_name} -> {handler_path}")
        return None

    try:
        # 동적 모듈 로드 — mtime 은 exec **전에** 뜬다(로드 중 편집이면 다음 호출이 재로드)
        try:
            _mtime = handler_path.stat().st_mtime
        except OSError:
            _mtime = 0.0
        spec = importlib.util.spec_from_file_location(f"tool_handler_{package_id}", handler_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        # 패키지별 참조 하나만 보관한다.
        _package_handlers_cache[package_id] = module
        _package_handler_mtimes[package_id] = _mtime
        print(f"[도구 핸들러 로드] {tool_name} <- {package_id}")

        return module

    except Exception as e:
        print(f"[도구 핸들러 로드 실패] {tool_name}: {e}")
        return None


def load_agent_tools(project_path: str, agent_id: str = None) -> List[Dict]:
    """
    에이전트별 도구 로드 (캐싱 지원)

    기본: 설치된 모든 도구 사용 가능
    제한: agents.yaml의 allowed_tools가 있으면 해당 도구만 사용

    Args:
        project_path: 프로젝트 경로
        agent_id: 에이전트 ID (필터링용)

    Returns:
        도구 정의 리스트
    """
    global _all_tools_cache, _all_tools_cache_time, _all_tools_cache_mtimes

    # 캐시 유효성 검사: TTL 내 + tool.json mtime 변화 없음 (2026-05-28 추가)
    cache_fresh = (
        _all_tools_cache
        and time.time() - _all_tools_cache_time < _CACHE_TTL
        and _scan_tool_json_mtimes() == _all_tools_cache_mtimes
    )
    if cache_fresh:
        all_tools = _all_tools_cache.copy()
    else:
        tools_path = get_tools_path()
        all_tools = []

        if tools_path.exists():
            for pkg_dir in active_paths(get_base_path()):
                if not pkg_dir.is_dir() or pkg_dir.name.startswith('.'):
                    continue
                tool_json_path = pkg_dir / "tool.json"
                if tool_json_path.exists():
                    try:
                        tool_def = json.loads(tool_json_path.read_text(encoding='utf-8'))
                        tools = _extract_tools_from_definition(tool_def)
                        # guide_file 필드는 AI에게 전달하지 않고 제거 (on-demand 로딩)
                        tools = _strip_guide_file_field(tools)
                        all_tools.extend(tools)
                    except Exception as e:
                        print(f"[도구 스캔 실패] {pkg_dir.name}: {e}")

        # 캐시 업데이트 (mtime 스냅샷 동반 — tool.json 변경 시 자동 무효화)
        _all_tools_cache = all_tools.copy()
        _all_tools_cache_time = time.time()
        _all_tools_cache_mtimes = _scan_tool_json_mtimes()

    from vocabulary_state import inventory, is_active
    owners = inventory()["tools"]
    all_tools = [t for t in all_tools if not owners.get(t.get("name")) or is_active(owners[t["name"]])]

    # agents.yaml에서 에이전트별 allowed_tools 확인
    if agent_id and project_path:
        allowed = _get_allowed_tools(project_path, agent_id)
        if allowed:
            all_tools = [t for t in all_tools if t["name"] in allowed]

    return all_tools


def _extract_tools_from_definition(tool_def: Any) -> List[Dict]:
    """도구 정의에서 도구 리스트 추출"""
    # {"tools": [...]} 형식
    if isinstance(tool_def, dict) and "tools" in tool_def:
        return tool_def["tools"]
    # 배열 형식
    elif isinstance(tool_def, list):
        return tool_def
    # 단일 도구 형식
    elif isinstance(tool_def, dict) and "name" in tool_def:
        return [tool_def]
    return []


def _strip_guide_file_field(tools: List[Dict]) -> List[Dict]:
    """도구 정의에서 guide_file 필드를 제거 (AI에게 불필요한 필드)"""
    stripped = []
    for tool in tools:
        if "guide_file" in tool:
            tool = dict(tool)
            tool.pop("guide_file", None)
        stripped.append(tool)
    return stripped


def _get_allowed_tools(project_path: str, agent_id: str) -> List[str]:
    """agents.yaml에서 에이전트의 allowed_tools 조회 (캐싱 지원)"""
    global _agents_yaml_cache

    agents_yaml = Path(project_path) / "agents.yaml"
    if not agents_yaml.exists():
        return []

    # 캐시 확인
    cache_key = str(project_path)
    if cache_key in _agents_yaml_cache:
        cache_time, agents_data = _agents_yaml_cache[cache_key]
        if time.time() - cache_time < _CACHE_TTL:
            for agent in agents_data.get("agents", []):
                if agent.get("id") == agent_id:
                    return agent.get("allowed_tools", [])
            return []

    try:
        import yaml
        agents_data = yaml.safe_load(agents_yaml.read_text(encoding='utf-8'))

        # 캐시 업데이트
        _agents_yaml_cache[cache_key] = (time.time(), agents_data)

        for agent in agents_data.get("agents", []):
            if agent.get("id") == agent_id:
                return agent.get("allowed_tools", [])
    except Exception as e:
        print(f"[agents.yaml 로드 실패] {e}")

    return []


def load_installed_tools(base_path: str = None) -> List[Dict]:
    """시스템에 설치된 모든 도구 로드 (프로젝트 없을 때 fallback)"""
    if base_path is None:
        tools_path = get_tools_path()
    else:
        tools_path = Path(base_path) / "data" / "packages" / "installed" / "tools"

    extra_tools = []

    if tools_path.exists():
        for tool_dir in active_paths(Path(base_path) if base_path else get_base_path()):
            if tool_dir.is_dir():
                tool_json = tool_dir / "tool.json"
                if tool_json.exists():
                    try:
                        tool_def = json.loads(tool_json.read_text(encoding='utf-8'))
                        tools = _extract_tools_from_definition(tool_def)
                        tools = _strip_guide_file_field(tools)
                        for t in tools:
                            extra_tools.append(t)
                            print(f"[도구 로드] {t.get('name')}")
                    except Exception as e:
                        print(f"[도구 로드 실패] {tool_dir.name}: {e}")

    return extra_tools


def get_all_tool_names() -> List[str]:
    """설치된 모든 도구 이름 반환"""
    return list(build_tool_package_map())


def clear_cache():
    """캐시 초기화. 매핑과 입력 판본은 재생성과 같은 잠금에서 함께 비운다."""
    global _tool_to_package_map, _tool_map_source
    global _all_tools_cache, _all_tools_cache_time, _all_tools_cache_mtimes
    with LOCK:
        _package_handlers_cache.clear()
        _package_handler_mtimes.clear()
        _tool_to_package_map = {}
        _tool_map_source = None
        _all_tools_cache = []
        _all_tools_cache_time = 0
        _all_tools_cache_mtimes.clear()
        _agents_yaml_cache.clear()
