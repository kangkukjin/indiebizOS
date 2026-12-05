"""기본 사전과 몸에 들인 부품의 위치 및 읽기 계약."""
import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import runtime_utils
from yaml_content import load_yaml


_editing = ContextVar("editing_parts", default=False)


@contextmanager
def source_parts():
    token = _editing.set(True)
    try:
        yield
    finally:
        _editing.reset(token)


def parts_directory(root=None):
    root = Path(root or runtime_utils.get_base_path())
    if not _editing.get() and runtime_utils.in_generation() and root == runtime_utils.get_base_path():
        return runtime_utils.get_code_data_root() / "parts"
    return root / "data/parts"


def shelf(root=None):
    base = Path(root or runtime_utils.get_base_path()) / "data/packages/not_installed"
    result = {}
    for parent in (base, base / "tools", base / "extensions", base / "apps"):
        if not parent.is_dir():
            continue
        for entry in sorted(parent.iterdir()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            if parent == base and entry.name in {"tools", "extensions", "apps"}:
                continue
            if entry.name in result:
                raise ValueError(f"선반 ID 충돌: {entry.name}")
            result[entry.name] = entry
    return result


def base_ids(root=None):
    """기본 자리가 가진 묶음·앱의 id."""
    root = Path(root or runtime_utils.get_base_path())
    if not _editing.get() and root.resolve() == Path(runtime_utils.get_base_path()).resolve():
        installed = runtime_utils.get_installed_packages_root()   # 봉인 세대는 자기 사본을 본다
    else:
        installed = root / "data/packages/installed"
    ids = {p.name for kind in ("tools", "extensions") if (installed / kind).is_dir()
           for p in (installed / kind).iterdir() if p.is_dir()}
    ids.update(p.stem for p in (root / "data/instruments").glob("*.yaml"))
    return ids


def part_directories(root=None, *, superseded=False):
    """몸에 들인 부품 폴더. 같은 id가 기본에 올라와 있으면 기본이 이긴다 — 그 부품은 읽히지 않는다.

    superseded=True 는 그렇게 물러난 부품만 낸다(part_lifecycle.yield_to_base 가 치운다).
    """
    directory = parts_directory(root)
    if not directory.is_dir():
        return
    held = sorted(p for p in directory.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    if not held:
        return
    taken = base_ids(root)
    yield from (p for p in held if (p.name in taken) == superseded)


def declarations(package):
    path = package / "ibl_actions.yaml"
    if not path.is_file():
        return {}
    doc = load_yaml(path.read_text(encoding="utf-8")) or {}
    return doc.get("nodes") or {doc["node"]: {"actions": doc["actions"]}}


def merge_catalog(base, overlay):
    for node, values in overlay.items():
        if node not in base:
            raise ValueError(f"부품의 노드가 없습니다: {node}")
        actions = base[node].get("actions") or {}
        other = values.get("actions") or {}
        collision = actions.keys() & other.keys()
        if collision:
            raise ValueError(f"어휘 충돌: {node}:{sorted(collision)}")
        base[node]["actions"] = {**actions, **other}


def overlay_path(root=None):
    return parts_directory(root) / ".catalog.json"


def load_catalog(path):
    document = load_yaml(Path(path).read_text(encoding="utf-8")) or {}
    overlay = overlay_path()
    if overlay.exists():
        nodes = document.setdefault("nodes", {})
        saved = json.loads(overlay.read_bytes())
        if any((nodes.get(node, {}).get("actions") or {}).keys() & (group.get("actions") or {}).keys()
               for node, group in saved.items()):
            # 부품 사전이 낡았다 — 같은 낱말이 기본으로 올라왔다. 지금 읽히는 부품에서 다시 짓는다.
            saved = compile_parts(None, nodes)
        merge_catalog(nodes, saved)
    return document


def compile_parts(root, nodes):
    output = {node: {"actions": {}} for node in nodes}
    for package in part_directories(root):
        merge_catalog(output, declarations(package))
    return {node: group for node, group in output.items() if group["actions"]}


def build_overlay(root, base_path):
    base = load_yaml(base_path.read_text(encoding="utf-8"))["nodes"]
    output = compile_parts(root, base)
    merge_catalog(base, output)
    return output
