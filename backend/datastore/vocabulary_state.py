"""보유 전체의 경로·소유권과 몸별 활성 선택. 폴더 위치는 최초 이관에만 쓴다."""
import copy
import json
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from filelock import FileLock
from pathlib import Path

import yaml

def get_base_path():
    from runtime_utils import get_base_path as resolve
    return resolve()
from vocabulary_policy import load_policy, required_packages

LOCK = threading.RLock()
_inventory_cache = {}
#: 한 도구 호출 안에서 재고 검증(보유 폴더 전체 stat)을 묶는 창 — inventory_scope 참조.
_SCOPE_WINDOW_S = 1.0
_scope = ContextVar("vocabulary_inventory_scope", default=None)
#: 고정 범위 표식 — 창 없이 범위 전체가 처음 검증한 재고 하나를 본다.
_PINNED = object()


@contextmanager
def inventory_scope(*, pinned=False):
    """한 도구 호출 동안 같은 재고를 다시 검증하지 않는다(긴문장 18회차 후속).

    inventory() 는 부를 때마다 보유 묶음의 정의 파일을 전부 stat 해 캐시를 검증한다. 도구 호출 한 번이
    인자 검사·도구 찾기·활성 판정으로 이 함수를 열두 번쯤 부르므로, 표 변환 69번에 stat 이 49만 번이었다.
    호출 하나 안에서는 처음 검증한 결과를 _SCOPE_WINDOW_S 동안 쓴다. 창을 두는 까닭은 오래 도는 호출
    (위임·반복) 안에서도 밖의 설치·삭제가 곧 보이게 하려는 것이다. 범위 밖의 조회는 종전대로 매번 검증한다.

    pinned=True 는 실행 없는 검사 하나(관용구 원장 공개 검사 — 호출자·저장 소비자 수백 개 컴파일)가
    재고 한 판을 끝까지 본다. 창을 두면 느린 PC 에서 검사 내내 창이 만료되어 컴파일마다 전체 stat 을
    되풀이했다(tv1 738초). 검사는 실행하지 않으므로 검사 도중의 설치는 다음 검사가 본다."""
    current = _scope.get()
    if current is not None and (current.get(_PINNED) or not pinned):
        yield
        return
    token = _scope.set({_PINNED: True} if pinned else {})
    try:
        yield
    finally:
        _scope.reset(token)
_state_cache = {}


def valid_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value):
        raise ValueError("묶음 ID 형식이 잘못되었습니다")
    return value


def _location_root(root: Path, location: str) -> Path:
    """installed 는 실행 코드 root(봉인 세대)의 사본, not_installed·활성 상태는 데이터 root(2026-10-27 G1)."""
    if location == "installed":
        from runtime_utils import get_base_path as _base, get_installed_packages_root
        if Path(root).resolve() == Path(_base()).resolve():
            return get_installed_packages_root()
    return Path(root) / "data" / "packages" / location


def inventory(root: Path = None) -> dict:
    """두 보관 폴더가 보유 정본. 내용은 import하지 않고 정의만 읽는다."""
    root = Path(root or get_base_path())
    from edition_parts import part_directories, parts_directory
    import runtime_utils
    held = _scope.get()
    parts_root = parts_directory(root)
    scope_key = (str(root), str(parts_root))
    # 실행 세대의 설치 파일만 불변이다. 원본 편집(source_parts)·다른 몸의 경로는
    # 매번 파일 변경을 검사한다. 활성 선택은 이 캐시와 별도로 read_state가 읽는다.
    sealed = (runtime_utils.in_generation() and root == runtime_utils.get_base_path()
              and parts_root != root / "data" / "parts")
    if held is not None:
        seen = held.get(scope_key)
        if seen and (held.get(_PINNED) or time.monotonic() - seen[0] < _SCOPE_WINDOW_S):
            return seen[1]
    with LOCK:
        # 같은 세대여도 라이브 앱이 동명의 부품을 가릴 수 있어 유효 부품 목록은 대조한다.
        parts = tuple(part_directories(root))
        cached = _inventory_cache.get(scope_key)
        if sealed and cached and cached[2] == parts:
            if held is not None:
                held[scope_key] = (time.monotonic(), cached[1])
            return cached[1]
        paths = []
        base = _location_root(root, "installed")
        for kind in ("tools", "extensions"):
            directory = base / kind
            if directory.is_dir():
                # 단위는 어휘 묶음이다 — 낱말·도구를 선언하지 않는 폴더(커널이 경로로 쓰는 확장)는 스위치가 없다.
                paths.extend((p, "installed") for p in sorted(directory.iterdir())
                             if p.is_dir() and not p.name.startswith((".", "_"))
                             and ((p / "tool.json").is_file()
                                  or (p / "ibl_actions.yaml").is_file() or (p / "handler.py").is_file()
                                  or (p / "manifest.json").is_file()))
        paths.extend((p, "part") for p in parts)
        stamps = tuple((str(p), tuple((name, (p / name).stat().st_mtime_ns,
                                      (p / name).stat().st_size)
                                     for name in ("tool.json", "ibl_actions.yaml", "manifest.json")
                                     if (p / name).is_file())) for p, _ in paths)
        if cached and cached[0] == stamps:
            if held is not None:
                held[scope_key] = (time.monotonic(), cached[1])
            return cached[1]
        packages, tools, actions = {}, {}, {}
        for path, location in paths:
            pid = valid_id(path.name)
            if pid in packages:
                raise ValueError(f"묶음 ID 충돌: {pid} (두 보관 폴더)")
            meta = json.loads((path / "manifest.json").read_text(encoding="utf-8")) if (path / "manifest.json").exists() else {}
            packages[pid] = {"path": path, "initial_active": location == "installed", "location": location, "manifest": meta}
            td = json.loads((path / "tool.json").read_text(encoding="utf-8")) if (path / "tool.json").exists() else {}
            definitions = td if isinstance(td, list) else td.get("tools", [td] if td.get("input_schema") else [])
            for tool in definitions:
                name = tool.get("name")
                if name:
                    if name in tools and tools[name] != pid:
                        raise ValueError(f"도구 이름 충돌: {name}")
                    tools[name] = pid
            fp = path / "ibl_actions.yaml"
            if fp.exists():
                doc = yaml.safe_load(fp.read_text(encoding="utf-8")) or {}
                nodes = doc.get("nodes") or {doc.get("node"): {"actions": doc.get("actions", {})}}
                for node, cfg in nodes.items():
                    for action in (cfg or {}).get("actions", {}):
                        key = f"{node}:{action}"
                        if key in actions:
                            raise ValueError(f"어휘 이름 충돌: {key}")
                        actions[key] = pid
        result = {"packages": packages, "tools": tools, "actions": actions}
        _inventory_cache[scope_key] = (stamps, result, parts)
        if held is not None:
            held[scope_key] = (time.monotonic(), result)
        return result


def state_path(root: Path = None) -> Path:
    # 데이터 경로가 몸마다 독립이다. 동기화 대상에 넣지 않는다.
    return Path(root or get_base_path()) / "data" / "vocabulary" / "activation.json"


@lru_cache(maxsize=32)
def _writer_lock(path):
    return FileLock(str(path), timeout=120)


def selection_lock(root=None):
    directory = state_path(root).parent
    directory.mkdir(parents=True, exist_ok=True)
    return _writer_lock(directory / ".selection.lock")


def write_state(state: dict, root: Path = None) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".activation-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    _state_cache.pop(str(path), None)


def read_state(root: Path = None) -> dict:
    with LOCK:
        path = state_path(root)
        if not path.exists():
            state = {"version": 1, "revision": 0,
                     "active": {pid: p["initial_active"] for pid, p in inventory(root)["packages"].items()}}
            # 원장이 없던 판(v1.5.2 까지)은 폴더 위치가 선택이었다 — 꺼 둔 묶음은 not_installed 에 남아 있다.
            # 필수 묶음은 끌 수 없으므로 옮기지 않는다.
            shelf = (Path(root) if root else get_base_path()) / "data" / "packages" / "not_installed"
            for pid, package in inventory(root)["packages"].items():
                if (package["location"] == "installed" and pid not in required_packages(root)
                        and (shelf / package["path"].parent.name / pid).is_dir()):
                    state["active"][pid] = False
            # 최초 설치에서도 원본이 잠든 위치라면 분리된 자식만 깨어나지 않는다.
            for pid, spec in _split_policy(root).items():
                if spec["source"] in state["active"]:
                    state["active"].pop(pid, None)
            state = _inherit_split_selections(state, root)
            write_state(state, root)
        stamp = (path.stat().st_mtime_ns, path.stat().st_size)
        cached = _state_cache.get(str(path))
        if cached and cached[0] == stamp:
            state = cached[1]
        else:
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
                assert state["version"] == 1 and type(state["revision"]) is int
                assert isinstance(state["active"], dict)
                assert all(type(v) is bool for v in state["active"].values())
            except (ValueError, KeyError, AssertionError, TypeError) as exc:
                raise ValueError("활성 원장이 손상되었습니다. 이전 원장을 복구해 주세요") from exc
        layout = path.parent.parent / "launcher_app_layout.json"
        if "apps" not in state and layout.is_file():
            legacy = json.loads(layout.read_text(encoding="utf-8")) if layout.is_file() else {}
            state = {**state, "apps": {app: mode for mode in ("removed", "uninstalled")
                                      for app in legacy.get(mode, [])}}
            write_state(state, root)
            stamp = (path.stat().st_mtime_ns, path.stat().st_size)
        inherited = _inherit_split_selections(state, root)
        if inherited is not state:
            state = inherited
            write_state(state, root)
            stamp = (path.stat().st_mtime_ns, path.stat().st_size)
        _state_cache[str(path)] = (stamp, state)
        return state


def _split_policy(root: Path = None) -> dict:
    try:
        return load_policy(root).get("bundle_splits", {})
    except FileNotFoundError:
        # 이관 선언이 없는 독립 사전에서도 기존 활성 원장은 읽을 수 있다.
        # 필수어휘 보호의 정책 로딩은 완화하지 않는다.
        return {}


def _inherit_split_selections(state: dict, root: Path = None) -> dict:
    """이미 선택한 기능의 패키지 경계만 바뀐 배포를 등가 상태로 한 번 이관한다.

    정본 정책에 있는 분리만 적용한다. 외부 manifest의 자기 선언으로 활성화하지
    않으며, 새 ID에 사람의 선택이 있으면 잠듦/쓰레기통을 포함해 덮어쓰지 않는다.
    캐시 적중 때도 확인해 뒤늦게 도착한 패키지 파일을 놓치지 않는다.
    """
    splits = _split_policy(root)
    pending = {pid: spec for pid, spec in splits.items()
               if pid not in state["active"] and spec["source"] in state["active"]}
    if not pending:
        return state
    inv = inventory(root)
    result = state
    for pid, spec in pending.items():
        source = spec["source"]
        if source not in inv["packages"] or pid not in inv["packages"]:
            continue
        # 소유권이 실제로 옮겨진 완성본만 이관한다(불완전 복사/다른 묶음 제외).
        if not spec["actions"] or any(inv["actions"].get(a) != pid for a in spec["actions"]):
            continue
        if result is state:
            result = copy.deepcopy(state)
        result["active"][pid] = state["active"][source]
        desktop = result.get("desktop") or {}
        placements = desktop.get("placements", {})
        origin = placements.get(source)
        if origin:
            pos = copy.deepcopy(origin)  # 분류와 쓰레기통의 복원 목적지를 유지한다.
            occupied = [p for p in [*placements.values(), *desktop.get("folders", {}).values()]
                        if p.get("parent") == pos["parent"]]
            for index in range(len(occupied) * 25 + 1):
                x, y = 24 + index % 5 * 116, 24 + index // 5 * 116
                if all(not (x < p["x"] + 116 and x + 116 > p["x"]
                            and y < p["y"] + 136 and y + 136 > p["y"]) for p in occupied):
                    pos.update(x=x, y=y)
                    break
            placements[pid] = pos
    if result is not state:
        result["revision"] += 1
    return result


def revision(root: Path = None) -> int:
    return read_state(root)["revision"]


MEMBER_PROFILE = "member"


def profile_selection(state: dict, package_id: str, profile: str) -> bool:
    """저장 선택의 의미. 주인 활성과 결합하기 전의 프로파일 선택이다."""
    prof = (state.get("profiles") or {}).get(profile) or {}
    return bool((prof.get("active") or {}).get(package_id, profile == MEMBER_PROFILE))


def profile_active_map(profile: str, root: Path = None) -> dict:
    """회원은 기본 사용 가능. 명시적으로 끈 묶음과 주인이 잠재운 묶음만 제외한다.

    액션의 회원 지원 여부·실행 위치·감사 지문은 member_profile이 별도로 집행한다.
    알 수 없는 프로파일은 계속 기본 비활성이다.
    """
    state = read_state(root)
    return {pid: bool(state["active"].get(pid, False) and profile_selection(state, pid, profile))
            for pid in state["active"]}


def is_active(package_id: str, root: Path = None, profile: str = None) -> bool:
    """주인 활성 ∩ 프로파일 선택. 회원 선택의 기본은 True, 나머지는 False."""
    if profile and profile != "owner":
        return profile_active_map(profile, root).get(package_id, False) and package_id in inventory(root)["packages"]
    return _is_active_owner(package_id, root)


def _is_active_owner(package_id: str, root: Path = None) -> bool:
    with LOCK:
        if package_id in required_packages(root):
            return True
        return read_state(root)["active"].get(package_id, False) and package_id in inventory(root)["packages"]


def package_path(package_id: str, root: Path = None) -> Path:
    pkg = inventory(root)["packages"].get(valid_id(package_id))
    if not pkg:
        raise ValueError(f"보유하지 않은 묶음: {package_id}")
    return pkg["path"]


def action_owner(node: str, action: str, cfg: dict = None, root: Path = None):
    inv = inventory(root)
    return inv["actions"].get(f"{node}:{action}") or inv["tools"].get((cfg or {}).get("tool"))


def sleeping_reason(package_id: str, root: Path = None):
    if package_id and not is_active(package_id, root):
        return f"'{package_id}' 묶음의 낱말은 잠들어 있습니다. 런처의 내 어휘에서 깨워 주세요"
    return None


def action_reason(node: str, action: str, cfg: dict = None, root: Path = None):
    return sleeping_reason(action_owner(node, action, cfg, root), root)


def require_tool_active(tool: str, root: Path = None) -> None:
    with LOCK:
        owner = inventory(root)["tools"].get(tool)
        why = sleeping_reason(owner, root)
        if why:
            raise ValueError(why)


def active_paths(root: Path = None) -> list:
    return [p["path"] for pid, p in inventory(root)["packages"].items() if is_active(pid, root)]


def invalidate_inventory() -> None:
    with LOCK:
        _inventory_cache.clear()
        held = _scope.get()
        if held is not None:
            held.clear()
