"""member_profile.py — 회원 프로파일: 부재(카탈로그)·권한(실행 직전 관문)·골격.

정본: docs/EXTERNAL_SERVICE_APP_HANDOFF.md §3-4·§3-5·§3-6 (2026-09-14, 1단계).

두 층을 각각 집행한다:
- 부재(visible): 회원 주체에서는 `data/member_manifest.json`(빌드 파생 — lands_on 선언 액션)에 있고
  회원 프로파일에 열린 묶음의 액션만 카탈로그에 선다. 나머지는 거절이 아니라 부재.
- 권한(gate): ibl_engine 의 잎마다 실행 직전에 같은 판정 + hub 는 감사 지문 대조 + body 는 몸 바인딩.
  선언 없음=거절(fail-closed). 주인 주체에는 None(무영향).

판정 축은 이름이 아니라 선언(lands_on·limb_op·path_audited·side_effect·회원 활성 원장)이다.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Optional

PROFILE = "member"
_cache = {"path": None, "mtime": None, "data": None}


def _root() -> Path:
    from runtime_utils import get_base_path
    return Path(get_base_path())


def manifest(root: Path = None) -> dict:
    """빌드 파생 회원 매니페스트(mtime 캐시). 없으면 빈 매니페스트(=회원에게 어휘 없음)."""
    p = Path(root or _root()) / "data" / "member_manifest.json"
    try:
        st = p.stat()
    except FileNotFoundError:
        return {"version": 1, "actions": {}}
    from part_manifest import part_surfaces
    body_members, _ = part_surfaces(root)
    stamp = (st.st_mtime_ns, id(body_members))
    if _cache["path"] == str(p) and _cache["mtime"] == stamp:
        return _cache["data"]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        data = {"version": 1, "actions": {}}
    data.setdefault("actions", {}).update(body_members)
    _cache.update(path=str(p), mtime=stamp, data=data)
    return data


def is_member_principal() -> bool:
    try:
        import principal
        return principal.current().kind == principal.KIND_MEMBER
    except Exception:
        return False


def entry(node: str, action: str, root: Path = None, *, op: str = None) -> Optional[dict]:
    declaration = (manifest(root).get("actions") or {}).get(f"{node}:{action}")
    if declaration is None:
        return None
    overrides = declaration.get("op_lands_on") or {}
    if op not in overrides:
        return declaration
    destination = overrides[op]
    if destination is False:
        return None  # 합친 대상의 주인 전용 op를 회원에게 새로 열지 않는다.
    result = {**declaration, "lands_on": destination}
    if destination == "hub":
        result.pop("member_transform", None)
        result.pop("limb_op", None)
    return result


def handler_fingerprint(pkg_dir: Path) -> str:
    """빌드와 같은 권한 코드/격리 부품 계약 지문."""
    from component_registry import handler_fingerprint as fingerprint
    return fingerprint(pkg_dir)


def _package_dir(package_id: str, root: Path = None) -> Optional[Path]:
    try:
        from vocabulary_state import package_path
        return Path(package_path(package_id, root)) if package_id else None
    except Exception:
        return None


def fingerprint_ok(e: dict, root: Path = None) -> bool:
    """hub 액션의 감사 지문이 현재 구현과 같은가 — 옛 표식으로 바뀐 코드를 자동 개방하지 않는다."""
    pa = e.get("path_audited") or {}
    pkg = _package_dir(e.get("package"), root)
    private = e.get('resource_scope') == 'member_private' and not e.get('package')
    if not pa.get("impl") or (pkg is None and not private):
        return False
    dependencies = pa.get('dependencies', {})
    if e.get('resource_scope') == 'app_shared' and not dependencies:
        return False
    if not isinstance(dependencies, dict):
        return False
    base = Path(root or _root()).resolve()
    for relative, expected in dependencies.items():
        relative_path = Path(relative)
        if relative_path.is_absolute() or '..' in relative_path.parts:
            return False
        # 배포판의 쓰기 공간(userData)과 실제 실행 엔진 위치는 다르다.
        dependency_root = Path(__file__).resolve().parents[1] if relative_path.parts[0] == 'backend' else base
        suffix = Path(*relative_path.parts[1:]) if relative_path.parts[0] == 'backend' else relative_path
        path = (dependency_root / suffix).resolve()
        if not path.is_relative_to(dependency_root) or not path.is_file():
            return False
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            return False
    if private:
        return {'backend/ibl/ibl_routing.py', 'backend/ibl/ibl_questions.py'}.issubset(dependencies)
    return handler_fingerprint(pkg) == str(pa.get("impl"))


def _package_open(e: dict, node: str, action: str, cfg: dict, root: Path = None) -> bool:
    from vocabulary_state import is_active, action_owner
    if e.get('resource_scope') == 'member_private':
        import member_runtime
        return bool((member_runtime.current() or {}).get('program_project')
                    and node == 'self' and not e.get('package') and not cfg.get('tool')
                    and (cfg.get('router') == 'system' and cfg.get('func') in ('ask_user', 'task_op')
                         or cfg.get('router') == 'workflow_engine')     # 정의 원장 — 회원 폴더의 것(boot_paths)
                    and (cfg.get('func') or cfg.get('router')) == (e.get('path_audited') or {}).get('impl'))
    pkg = e.get("package") or action_owner(node, action, cfg, root)
    if not pkg:
        return False   # 코어(패키지 없음) 액션은 1단계에서 회원에게 열지 않는다 — 지문 대상이 없다
    return is_active(pkg, root, profile=PROFILE)


def _body_supported(e: dict) -> bool:
    """브라우저는 구현한 작업만 소개한다. 변환기는 별도 감사 뒤 읽기/쓰기로 전달된다."""
    if e.get("lands_on") != "body":
        return True
    import principal
    import limb_keys
    rec = limb_keys.get_by_device(principal.current().device_id) or {}
    import member_home
    if member_home.serves(rec):
        if (e.get("limb_op") or {}).get("op") == "script":
            # 일반 파일 봉투로 프로그램을 실행할 수 없다. 서명 등록한 대화창의 감사된 변환만.
            import member_runtime
            policy = (member_runtime.current() or {}).get("policy") or {}
            return bool(policy.get("talk_scripts", True) is True and rec.get("web")
                        and rec.get("member_id") == principal.current().id
                        and e.get("member_transform") == "script_ops:member_script")
        return (e.get("limb_op") or {}).get("op") in member_home.LIMB_OPS | {"media", "location"}
    if e.get("member_transform") or (rec.get("env") or {}).get("client") != "web":
        return True
    return (e.get("limb_op") or {}).get("op") in {
        "read", "write", "list", "mkdir", "file_move", "script", "media", "location", "info",
    }


def visible(node: str, action: str, cfg: dict, root: Path = None) -> bool:
    """부재 층 — 회원 주체가 아니면 항상 True(무영향)."""
    if not is_member_principal():
        return True
    e = entry(node, action, root)
    if not e:
        return False
    if not _package_open(e, node, action, cfg or {}, root):
        return False
    if not _body_supported(e):
        return False
    if (e.get("lands_on") == "hub" or e.get("member_transform")) and not fingerprint_ok(e, root):
        return False
    return True


def gate(node: str, action: str, cfg: dict, root: Path = None, *, params: dict = None) -> Optional[dict]:
    """권한 층 — 실행 직전. 회원 주체에서 통과 못 하면 거절 봉투, 아니면 None."""
    if not is_member_principal():
        return None
    q = f"{node}:{action}"
    from ibl_ops import resolve_op
    e = entry(node, action, root, op=resolve_op(cfg, params))
    if not e:
        return {"success": False, "error_type": "permission",
                "error": f"[{q}] 은(는) 외부사용자용으로 지원되지 않는 기능입니다."}
    if not _package_open(e, node, action, cfg or {}, root):
        return {"success": False, "error_type": "permission",
                    "error": f"[{q}] 의 묶음이 회원 프로파일에 잠들어 있습니다."}
    if not _body_supported(e):
        return {"success": False, "error_type": "capability", "error": "이 기기의 웹앱에서 지원하지 않는 기능입니다"}
    if e.get("lands_on") == "hub" or e.get("member_transform"):
        if not fingerprint_ok(e, root):
            return {"success": False, "error_type": "permission",
                    "error": f"[{q}] 의 감사 표식이 현재 구현과 다릅니다 — 재감사 전에는 열리지 않습니다."}
        if e.get("lands_on") == "hub":
            return None
    import principal
    if e.get("lands_on") != "body" or not e.get("limb_op"):
        return {"success": False, "error_type": "permission", "error": "회원 실행 선언 불완전"}
    if e.get("member_transform") == "script_ops:member_script":
        import member_runtime
        state = member_runtime.current()
        if not state or not principal.current().device_id or state["device_id"] != principal.current().device_id:
            return {"success": False, "error_type": "permission", "error": "스크립트 실행에는 인증된 회원 턴이 필요합니다"}
    from member_bridge import has_body
    if not principal.current().device_id or not has_body(principal.current().device_id):
        return {"success": False, "error_type": "no_body", "error": "회원 기기가 연결되어 있지 않습니다"}
    return None


_OWNER_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|EMAIL", re.I)
_scrub_cache = {"stamp": None, "pattern": None, "labels": None}


def _owner_strings() -> dict:
    """회원에게 나가면 안 되는 주인의 문자열 — 환경 변수의 키·토큰·주소 값과 허브의 경로 머리."""
    labels = {v.strip(): "***" for k, v in os.environ.items() if _OWNER_NAME.search(k) and len(v.strip()) >= 8}
    labels[str(_root())] = "<hub>"
    labels[str(Path.home())] = "<home>"
    return labels


def scrub(value):
    """허브에서 돈 낱말의 결과를 회원에게 돌려주기 전에 주인의 키 값과 허브 경로를 가린다.

    낱말마다 오류 문구를 다듬어도 원천이 요청 주소를 되돌려 주는 길(파싱 실패의 raw, 라이브러리 예외 문구)이
    남는다 — 값 자체를 한 자리에서 가린다(2026-12-10, 회원 낱말 개방). 값의 구조와 자료형은 바꾸지 않는다.
    """
    labels = _owner_strings()
    stamp = frozenset(labels.items())
    if _scrub_cache["stamp"] != stamp:
        pattern = re.compile("|".join(re.escape(text) for text in sorted(labels, key=len, reverse=True)))
        _scrub_cache.update(stamp=stamp, pattern=pattern, labels=labels)
    pattern, labels = _scrub_cache["pattern"], _scrub_cache["labels"]

    def walk(item):
        if isinstance(item, str):
            return pattern.sub(lambda m: labels[m.group(0)], item)
        if isinstance(item, dict):
            return {key: walk(val) for key, val in item.items()}
        if isinstance(item, list):
            return [walk(val) for val in item]
        if isinstance(item, tuple):
            return tuple(walk(val) for val in item)
        return item
    return walk(value)


def scrub_hub_result(node: str, action: str, params: dict, result):
    """회원 주체에서 허브에 착지한 낱말의 결과만 가린다. 회원 기기에서 온 값(body 착지)은 회원의 것이라 그대로 둔다."""
    if not is_member_principal():
        return result
    try:
        from ibl_registry import load_nodes_installed
        from ibl_ops import resolve_op
        cfg = ((load_nodes_installed() or {}).get("nodes", {}).get(node, {}).get("actions") or {}).get(action) or {}
        e = entry(node, action, op=resolve_op(cfg, params if isinstance(params, dict) else {}))
    except Exception:
        e = None
    if e and e.get("lands_on") == "body":
        return result
    return scrub(result)


def skeletonize(code: str) -> str:
    """사전에 실재하는 액션 이름만 남긴다. 슬롯 이름·fn 이름·주석도 사적일 수 있다."""
    if not code:
        return ""
    from ibl_registry import load_nodes_installed
    nodes = (load_nodes_installed() or {}).get("nodes", {})
    public = {f"{n}:{a}" for n, cfg in nodes.items() for a in (cfg.get("actions") or {})}
    return " >> ".join(f"[{q}]" for q in re.findall(r"\[([A-Za-z_]+:[A-Za-z_]+)\]", code) if q in public)
