"""부품의 호출처와 설치·제거 영향을 선언 원문에서 계산한다."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from edition_parts import declarations, part_directories
import runtime_utils
from vocabulary_state import inventory, inventory_scope, read_state
from yaml_content import load_yaml

CALL = re.compile(r"\[(sense|self|limbs|others|engines|table|fn|noun):([\w-]+)\]")
# 소개 글은 낱말을 대괄호 호출이 아니라 이름만으로도 가리킨다("웹은 limbs:browser").
# 낱말 이름은 ASCII다 — 뒤에 붙은 조사("self:read로")는 이름이 아니다.
NAME = re.compile(r"(?<![A-Za-z0-9_:-])(sense|self|limbs|others|engines|table):([a-z][a-z0-9_]*)")


def _source(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


@lru_cache(maxsize=4096)
def _file_text(path, modified, size):
    return Path(path).read_text(encoding="utf-8")


def source_file(path):
    stat = path.stat()
    return _file_text(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _function_map(directory, version):
    from function_store import snapshot
    return {row["name"]: row["source"] for row in snapshot(directory)["records"].values()
            if row.get("source") and row.get("state") != "retired"}


@lru_cache(maxsize=4)
def _shipped_functions(manifest, stamp):
    result = {}
    for name, relative in json.loads(source_file(manifest)).items():
        path = manifest.parent / relative
        if path.is_file() and path.resolve().is_relative_to(manifest.parent.resolve()):
            source = source_file(path)
            result[name] = (load_yaml(source) or {}).get("code", "") if path.suffix == ".yaml" else source
    return result


def functions(root, *, shipped_only=False):
    directory = Path(root) / "data/workflows"
    index = directory / "catalog.json"
    if shipped_only or not index.is_file():
        manifest = Path(root) / "data/idioms/installed.json"
        if not manifest.exists():
            return {}
        return _shipped_functions(manifest, manifest.stat().st_mtime_ns)
    return _function_map(directory, index.stat().st_mtime_ns)


def called(node, name, definitions):
    """`[fn:이름]`·`[noun:이름]` 이 가리키는 정의의 열쇠들 — 종류별 방법과 프로젝트의 명사는 어느 것이 불릴지 모르므로 모두."""
    name = "noun:" + name if node == "noun" else name
    return [name, *(key for key in definitions if key.startswith(name + "@"))]


def words(value, definitions):
    result, seen = set(), set()
    pending = [_source(value)]
    while pending:
        for node, name in CALL.findall(pending.pop()):
            if node not in ("fn", "noun"):
                result.add(f"{node}:{name}")
                continue
            for key in called(node, name, definitions):
                if key not in seen:
                    seen.add(key)
                    pending.append(definitions.get(key, ""))
    return result


def named_words(text):
    """글이 호출하거나 이름으로 가리키는 낱말."""
    return {f"{node}:{name}" for node, name in NAME.findall(text)}


def app_sources(path):
    for node, group in declarations(path).items():
        for action, cfg in (group.get("actions") or {}).items():
            app = cfg.get("app")
            if app:
                yield app.get("instrument", action), app
    if not (path / "tool.json").exists():
        for file in path.glob("*.yaml"):
            if file.name != "ibl_actions.yaml":
                app = load_yaml(source_file(file))
                if isinstance(app, dict) and app.get("instrument"):
                    yield app["instrument"], app


def package_dependencies(path, owners, definitions):
    result = {owners[word] for _, app in app_sources(path)
              for word in words(app, definitions) if word in owners}
    manifest = path / "manifest.json"
    if manifest.exists():
        meta = json.loads(source_file(manifest))
        if meta.get("format") == "iblpack":
            result.update(meta.get("dependencies") or {})
    return result - {path.name}


def install_sources(pid, available, owned, root):
    owners = dict(inventory(root)["actions"])
    for name, path in available.items():
        for node, group in declarations(path).items():
            for action in group.get("actions") or {}:
                owners.setdefault(f"{node}:{action}", name)
    definitions = functions(root)
    result = {}
    def visit(name):
        if name in result:
            return
        if name in owned:
            from vocabulary_state import is_active
            if not is_active(name, root):
                raise ValueError(f"의존 묶음을 먼저 켜세요: {name}")
            return
        if name not in available:
            raise ValueError(f"기대는 부품이 선반에 없습니다: {name}")
        path = result[name] = available[name]
        for dep in sorted(package_dependencies(path, owners, definitions)):
            visit(dep)
    visit(pid)
    return result


def owned_app_sources(root, packages):
    for path in sorted((Path(root) / "data/instruments").glob("*.yaml")):
        app = load_yaml(source_file(path))
        if isinstance(app, dict) and app.get("instrument"):
            yield app["instrument"], path, app["instrument"], app
    for pid, package in packages.items():
        for name, app in app_sources(package):
            path = package / "ibl_actions.yaml"
            if not path.is_file():
                path = package / (name + ".yaml")
            yield pid, path, name, app


def consumer_sources(root):
    data = Path(root) / "data"
    packages = {pid: entry["path"] for pid, entry in inventory(root)["packages"].items()}
    for _, _, name, app in owned_app_sources(root, packages):
        yield "apps", name, app
    for name, code in functions(root).items():
        yield "idioms", name, code
    for path in sorted((data / "guides").glob("*.md")):
        yield "guides", path.name, source_file(path)
    scripts = data / "scripts"
    for suffix in ("*.py", "*.ibl", "*.sh", "*.js"):
        for path in sorted(scripts.rglob(suffix)):
            yield "scripts", str(path.relative_to(scripts)), source_file(path)
    events = data / "calendar_events.json"
    if events.exists():
        for row in json.loads(source_file(events)).get("events", []):
            yield "schedules", row["id"], (row.get("action_params") or {}).get("pipeline", "")


def impact_table(root, candidates=None):
    owners = dict(inventory(root)["actions"])
    sources = list(consumer_sources(root))
    for pid, package in (candidates or {}).items():
        for node, group in declarations(package).items():
            for word in group.get("actions") or {}:
                owners.setdefault(f"{node}:{word}", pid)
        sources.extend(("apps", name, app) for name, app in app_sources(package))
    table = {}
    definitions = functions(root)
    for kind, name, source in sources:
        for pid in {owners[w] for w in words(source, definitions) if w in owners}:
            table.setdefault(pid, {}).setdefault(kind, set()).add(str(name))
    return {pid: {kind: sorted(names) for kind, names in groups.items()}
            for pid, groups in table.items()}


def removal_plan(pid, root=None):
    root = root or runtime_utils.get_base_path()
    inv = inventory(root)
    packages = inv["packages"]
    definitions = functions(root)
    deps = {name: package_dependencies(entry["path"], inv["actions"], definitions)
            for name, entry in packages.items()}
    removing = {pid}
    while True:
        more = {name for name, needs in deps.items() if needs & removing} - removing
        if not more:
            break
        removing.update(more)
    others = removing - {pid}
    impact = impact_table(root)
    base_apps = set()
    for path in (Path(root) / "data/instruments").glob("*.yaml"):
        app = load_yaml(source_file(path))
        if isinstance(app, dict) and any(inv["actions"].get(w) in removing for w in words(app, definitions)):
            base_apps.add(app.get("instrument", path.stem))
    return {"dependents": sorted(p for p in others if packages[p]["location"] == "part"),
            "base_dependents": sorted(base_apps | {p for p in others if packages[p]["location"] != "part"}),
            "impact": {p: impact.get(p, {}) for p in sorted(removing)}}


@lru_cache(maxsize=4)
def _catalog_words(path, stamp):
    catalog = load_yaml(source_file(path)) or {}
    return {f"{node}:{action}": cfg.get("tool") for node, group in catalog.get("nodes", {}).items()
            for action, cfg in (group.get("actions") or {}).items()}


@lru_cache(maxsize=4)
def _shelf_words(stamps):
    return frozenset(f"{node}:{action}" for path, _ in stamps
                     for node, group in declarations(Path(path)).items() for action in group.get("actions") or {})


def shelf_words(root):
    """선반에 놓인 묶음이 선언한 낱말 — 이 몸에 없지만 무엇인지는 아는 이름."""
    from edition_parts import shelf
    files = [path / "ibl_actions.yaml" for path in shelf(root).values()]
    return _shelf_words(tuple((str(f.parent), f.stat().st_mtime_ns) for f in files if f.is_file()))


@inventory_scope()
def unavailable(refs, *, known_only=False):
    """낱말들 가운데 이 몸에 없는 것 — 임자가 꺼졌거나, 어느 사전에도 없다.

    known_only: 이름으로만 가리킨 것에 쓴다. 꺼진 묶음·선반 묶음의 낱말만 없는 것으로 보고,
    어디에도 없는 이름(옛 이름을 적은 이력 문구)은 건드리지 않는다.
    """
    root = runtime_utils.get_base_path()
    path = runtime_utils.get_vocabulary_path()
    if not refs or not path.exists():
        return set()
    core = _catalog_words(path, path.stat().st_mtime_ns)
    inv = inventory(root)
    from vocabulary_state import is_active
    shelved = shelf_words(root) if known_only else None
    missing = set()
    for word in refs:
        owner = inv["actions"].get(word) or inv["tools"].get(core.get(word))
        if owner:
            absent = not is_active(owner, root)
        else:
            absent = word not in core and (shelved is None or word in shelved)
        if absent:
            missing.add(word)
    return missing


def source_availability(source):
    refs = words(source, functions(runtime_utils.get_base_path()))
    return refs, unavailable(refs)


def project_absence(owner):
    """예약·트리거의 소유 프로젝트가 지금 없으면 그 이유, 있거나 알 수 없으면 None.

    삭제 통로마다 예약을 지우지 않고 볼 때마다 계산한다 — 앱 밖에서 폴더가 사라져도 걸리고,
    휴지통에서 되돌리거나 같은 이름으로 다시 만들면 예약도 되살아난다.
    """
    if not owner or owner == "__system_ai__":
        return None
    root = runtime_utils.get_base_path() / "projects"
    if not root.is_dir():
        return None
    if not (root / owner).is_dir():
        return f"프로젝트 '{owner}'이(가) 없습니다"
    try:
        rows = json.loads(source_file(root / "projects.json"))
        items = {unicodedata.normalize("NFC", row["id"]): row for row in rows}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    current, seen = unicodedata.normalize("NFC", owner), set()
    while current in items and current not in seen:   # 폴더째 버리면 표시는 폴더에만 붙는다
        seen.add(current)
        if items[current].get("in_trash"):
            return f"프로젝트 '{owner}'이(가) 휴지통에 있습니다"
        current = unicodedata.normalize("NFC", items[current].get("parent_folder") or "")
    return None


def schedule_view(task):
    absence = project_absence(task.get("owner_project_id")) if task.get("action") else None
    if absence:
        return {**task, "paused": True, "missing_project": absence}
    code = (task.get("action_params") or {}).get("pipeline")
    if code and task.get("action") == "run_pipeline":
        _, missing = source_availability(code)
        if missing:
            return {**task, "paused": True, "missing_actions": sorted(missing)}
    return task


@inventory_scope(pinned=True)
def visible_guides(directory, filenames):
    visible = set()
    for name in filenames:
        path = directory / name
        if path.parent != directory or not path.is_file():
            visible.add(name)
            continue
        refs, missing = source_availability(source_file(path))
        if not refs or refs - missing:
            visible.add(name)
    return visible
