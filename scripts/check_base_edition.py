#!/usr/bin/env python3
"""기본판 참조·런처 결합을 측정하고, 임시 몸에서만 활성·설치·부팅 관문을 실행한다."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from edition_parts import declarations, shelf
from part_references import functions, impact_table, owned_app_sources, words
from vocabulary_state import inventory


def references(root):
    base = {pid: entry["path"] for pid, entry in inventory(root)["packages"].items()
            if entry["location"] == "installed"}
    packages = {**shelf(root), **base}
    owners = {f"{node}:{action}": pid for pid, path in packages.items()
              for node, group in declarations(path).items() for action in group["actions"]}
    paths = {pid: set() for pid in packages}
    # 서버와 묶음이 같은 DB 파일을 직접 여는 결합도 포함한다.
    databases = {}
    manager_clients = {}
    db = re.compile(r"""['"]([a-z_]+\.db)['"]""")
    for pid, path in packages.items():
        for file in path.glob("*.py"):
            source = file.read_text(encoding="utf-8")
            for name in re.findall(r"^\s*from ([a-z_]+_manager) import", source, re.M):
                manager_clients.setdefault(name, set()).add(pid)
            for name in db.findall(source):
                databases.setdefault(name, set()).add(pid)
    launcher_apps = {}
    apps = {file.stem: file.read_text(encoding="utf-8") for file in (root / "data/instruments").glob("*.yaml")}
    for pid, package in packages.items():
        declaration = package / (pid + ".yaml")
        if declaration.is_file() and not (package / "tool.json").is_file():
            apps[pid] = declaration.read_text(encoding="utf-8")
    app_refs = {name: set() for name in apps}
    from yaml_content import load_yaml
    script_registry = root / "data/scripts/registry.yaml"
    scripts = (load_yaml(script_registry.read_text()) or {}) if script_registry.is_file() else {}
    for app, declaration in apps.items():
        for script in re.findall(r'\[self:script\]\s*\{\s*id:\s*"([^"]+)"', declaration):
            filename = (scripts.get(script) or {}).get("file")
            if filename and (root / "data/instruments" / Path(filename).name).is_file():
                launcher_apps.setdefault(app, set()).add("data/instruments/" + Path(filename).name)
    from vocabulary_policy import required_packages
    required = required_packages(root)
    launcher = {}
    # 코드의 패키지 파일 경로와 IBL 호출을 센다. 튜토리얼·과거 이력은 실행 결합이 아니다.
    literal = re.compile(r"""(?:tools[/\\]|['"]tools['"]\s*[,/]\s*['"])([\w-]+)""")
    calls = re.compile(r"\[([a-z]+:[\w-]+)\]")
    sources = list((root / "backend").rglob("*.py")) + list((root / "scripts").glob("*.py"))
    sources += list((root / "data/instruments").glob("*.yaml"))
    sources += list((root / "frontend/src").rglob("*.tsx")) + list((root / "frontend/src").rglob("*.ts"))
    sources += list((root / "phone-companion/app/src/main/python").glob("*.py"))
    sources += list((root / "data/system_docs").glob("*.md")) + list(root.glob("README*.md"))
    for file in sources:
        if "__pycache__" in file.parts:
            continue
        source = file.read_text(encoding="utf-8")
        relative = file.relative_to(root).as_posix()
        named = set(literal.findall(source)) & packages.keys()
        if file.parent == root / "backend/surface" and file.name.startswith("api_"):
            for name in re.findall(r"\b[a-z_]+\.db\b", source):
                if name.startswith(file.stem.removeprefix("api_") + "_") or name == file.stem[4:] + ".db":
                    named.update(databases.get(name, ()))
            for manager in re.findall(r"^\s*from ([a-z_]+_manager) import", source, re.M):
                if manager == file.stem[4:] + "_manager":
                    named.update(manager_clients.get(manager, ()))
        for app in apps:
            if re.search(r"""['"]""" + re.escape(app) + r"""['"]""", source):
                app_refs[app].add(relative)
        if file.suffix in {".tsx", ".py"} and not file.name.startswith("test_"):
            for app, declaration in apps.items():
                if (re.search(r"['\"]" + re.escape(app) + r"['\"]", source)
                        or (file.suffix == ".tsx" and re.search(r"\b" + re.escape(app) + r":\s*<", source))
                        or (file.parent.name == "instruments" and file.stem in declaration)):
                    launcher_apps.setdefault(app, set()).add(relative)
        # 기본 앱 선언의 호출은 아래에서 관용구까지 펼쳐 소유자와 함께 한 번 센다.
        called = set() if file.parent == root / "data/instruments" else {
            owners[word] for word in calls.findall(source) if word in owners}
        for pid in named | called:
            paths[pid].add(relative)
        if file.parent == root / "backend/surface" and file.name.startswith("api_"):
            for pid in named:
                launcher.setdefault(pid, set()).add(relative)
    definitions = functions(root, shipped_only=True)
    dependencies = {}
    for owner, path, app, declaration in owned_app_sources(root, base):
        for word in sorted(words(declaration, definitions)):
            target = owners.get(word)
            if target and target != owner:
                dependencies.setdefault(target, []).append({
                    "owner": owner, "app": app, "path": path.relative_to(root).as_posix(), "word": word})
    report = {
        "required_packages": sorted(required),
        "base_app_dependencies": dependencies,
        "launcher_apps": {p: sorted(files) for p, files in sorted(launcher_apps.items())},
        "app_references": {p: sorted(files) for p, files in sorted(app_refs.items())},
        "launcher_packages": {p: sorted(files) for p, files in sorted(launcher.items())},
        "references": {p: sorted(files) for p, files in sorted(paths.items())},
        "consumers": impact_table(root, candidates=shelf(root)),
    }
    report["reference_counts"] = {
        pid: len(blockers(report, {pid})[pid]) for pid in sorted(packages.keys() | apps.keys())}
    return report


def blockers(report, moving):
    result = {}
    for pid in sorted(moving):
        paths = set(report["references"].get(pid, ())) | set(report["app_references"].get(pid, ()))
        paths.update(report["launcher_apps"].get(pid, ()))
        paths.difference_update(f"data/instruments/{name}.yaml" for name in moving)
        for app in report["base_app_dependencies"].get(pid, ()):
            if app["owner"] not in moving:
                paths.add(f"{app['path']} ({app['app']} → {app['word']})")
        if pid in report["required_packages"]:
            paths.add("필수 묶음")
        result[pid] = sorted(paths)
    return result


def staged_blockers(root):
    removed = subprocess.check_output(["git", "diff", "--cached", "--no-renames", "--name-only",
                                       "--diff-filter=D", "-z"], cwd=root)
    candidates = set()
    for raw in removed.split(b"\0"):
        path = Path(os.fsdecode(raw))
        if path.parts[:2] == ("data", "instruments") and path.suffix == ".yaml":
            candidates.add(path.stem)
        elif path.parts[:3] == ("data", "packages", "installed") and len(path.parts) >= 6:
            candidates.add(path.parts[4])
    if not candidates:
        return {}
    with tempfile.TemporaryDirectory(prefix="edition-index-") as work:
        dest = Path(work)
        subprocess.run(["git", "checkout-index", "--all", "--prefix=" + str(dest) + os.sep],
                       cwd=root, check=True)
        moved = candidates & shelf(dest).keys()
        return blockers(references(dest), moved) if moved else {}


def copy_base(root, dest, *, include_shelf=False):
    """현재 작업 트리의 추적 파일만 격리한다. 왕복 검사에서만 선반을 함께 담는다."""
    listing = subprocess.check_output(["git", "ls-files", "-z", "--cached"],
                                      cwd=root)
    for encoded in listing.split(b"\0"):
        if not encoded:
            continue
        name = os.fsdecode(encoded)
        path = Path(name)
        if not include_shelf and name.startswith("data/packages/not_installed/"):
            continue
        source = root / path
        if source.is_file() or source.is_symlink():
            target = dest / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)


def isolated_env(dest):
    env = {k: v for k, v in os.environ.items() if not k.startswith("INDIEBIZ_")}
    env.update(INDIEBIZ_BASE_PATH=str(dest), INDIEBIZ_RUNTIME_STATE_DIR=str(dest / "run"),
               INDIEBIZ_EMBEDDING_RUNTIME_AUTO="0", INDIEBIZ_FFMPEG_AUTO="0",
               PYTHONPATH=os.pathsep.join(str(dest / p) for p in ("backend", "scripts")))
    return env


def boot_check(dest, env):
    with socket.socket() as bound:
        bound.bind(("127.0.0.1", 0))
        port = bound.getsockname()[1]
    env = {**env, "INDIEBIZ_API_PORT": str(port)}
    log = dest / "boot.log"
    with log.open("w") as stream:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "api:app", "--host", "127.0.0.1",
                                 "--port", str(port)], cwd=dest, env=env, stdout=stream, stderr=stream)
    try:
        deadline = time.monotonic() + 120
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
                    body = json.load(resp)
                    if resp.status == 200 and body.get("status") in {"ok", "healthy"}:
                        return
            except (OSError, urllib.error.URLError):
                time.sleep(.25)
        raise RuntimeError("격리 기본판 부팅 실패\n" + log.read_text()[-2500:])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def check_surfaces(root):
    from ibl_access import build_environment
    from ibl_registry import load_nodes_installed, code_is_own
    from api_launcher_web import _derive_instruments
    from part_references import consumer_sources, functions, words, schedule_view, source_availability
    from vocabulary_state import inventory_scope, read_state, write_state
    from vocabulary_policy import required_packages
    from guide_registry import topic_guides
    import copy
    from part_references import named_words
    original = read_state(root)
    inv = inventory(root)
    sources = list(consumer_sources(root))
    defs = functions(root)
    named = {}
    for pid in sorted(set(inv["packages"]) - required_packages(root)):
        state = copy.deepcopy(original)
        state["active"][pid] = False
        state["revision"] += 1
        write_state(state, root)
        with inventory_scope(pinned=True):
            owned = {w for w, p in inv["actions"].items() if p == pid}
            nodes = load_nodes_installed()["nodes"]
            assert not any(w in owned for n, cfg in nodes.items() for w in
                           (f"{n}:{a}" for a in cfg.get("actions") or {})), pid
            prompt = build_environment()
            # 호출 꼴이 아니라 이름만으로 가리킨 것도 소개다("웹은 limbs:browser").
            left = owned & (named_words(prompt) | named_words(build_environment(compact=True)))
            if left:
                named[pid] = sorted(left)
            from ibl_access import idioms_map
            idioms = idioms_map(None)
            apps = {a["id"] for a in _derive_instruments()["instruments"]}
            guides = set().union(*topic_guides().values())
            for word in owned:
                assert f"[{word}]" not in prompt and not code_is_own(f"[{word}]{{}}"), (pid, word)
            for kind, name, code in sources:
                used = words(code, defs)
                if not owned.intersection(used):
                    continue
                if kind == "apps":
                    assert name not in apps, (pid, name)
                elif kind == "idioms":
                    assert f"[fn:{name}]" not in idioms, (pid, name)
                elif kind == "guides" and used == source_availability(code)[1]:
                    assert name not in guides, (pid, name)
                elif kind == "schedules":
                    assert schedule_view({"action":"run_pipeline","action_params":{"pipeline":code}})["paused"]
        original = {**original, "revision": state["revision"]}
    if named:
        raise SystemExit("끈 묶음의 낱말 이름이 소개문에 남음: " + json.dumps(named, ensure_ascii=False))
    print("기본 선택 전환 및 실행·소개·앱·가이드·예약 표면 검사 통과", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", action="append", help="기본 참조가 남은 부품이면 종료 코드 1")
    parser.add_argument("--staged", action="store_true", help="기본에서 선반으로 내리는 변경 검사")
    parser.add_argument("--standalone", action="store_true", help="선반·부품 없이 부팅 및 기본 검사")
    parser.add_argument("--surfaces", action="store_true", help="격리 몸에서 묶음별 끄기 검사")
    parser.add_argument("--roundtrip", action="store_true", help="설치·제거·복구와 기본 파일 보존 검사")
    args = parser.parse_args()
    if args.staged:
        blocked = staged_blockers(ROOT)
        print(json.dumps(blocked, ensure_ascii=False))
        return int(any(blocked.values()))
    if args.roundtrip:
        subprocess.run([sys.executable, "-m", "pytest", "backend/test_edition_parts.py",
                        "backend/test_vocabulary_archive.py", "backend/test_part_libraries.py"], check=True, cwd=ROOT)
    if args.standalone or args.surfaces:
        with tempfile.TemporaryDirectory(prefix="indiebiz-base-") as work:
            dest = Path(work)
            copy_base(ROOT, dest)
            env = isolated_env(dest)
            if args.standalone:
                boot_check(dest, env)
                print("선반·부품 없이 /health 통과", flush=True)
                # 추적 파일 목록에 의존하는 문서 마커와 배포 검사는 정본 인덱스의 읽기 전용 사본을 사용한다.
                gitdir = Path(subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"], cwd=ROOT, text=True).strip())
                index = dest / ".edition-index"
                shutil.copyfile(gitdir / "index", index)
                check_env = {**env, "GIT_DIR": str(gitdir), "GIT_INDEX_FILE": str(index),
                             "GIT_WORK_TREE": str(dest), "GIT_OPTIONAL_LOCKS": "0"}
                subprocess.run([sys.executable, "scripts/build_ibl_nodes.py", "--check"],
                               check=True, cwd=dest, env=check_env)
                subprocess.run([sys.executable, "-m", "pytest", "backend/test_vocabulary_state.py",
                                "backend/test_vocabulary_lifecycle.py"], check=True, cwd=dest, env=env)
            if args.surfaces:
                subprocess.run([sys.executable, "-c", "from check_base_edition import *; check_surfaces(ROOT)"],
                               check=True, cwd=dest, env=env)
    if args.candidate or not (args.roundtrip or args.standalone or args.surfaces):
        report = references(ROOT)
        if args.candidate:
            moving = set(args.candidate)
            unknown = moving - report["references"].keys() - report["app_references"].keys()
            if unknown:
                parser.error("기본 또는 선반에서 찾지 못한 ID: " + ", ".join(sorted(unknown)))
            blocked = blockers(report, moving)
            output = blocked[args.candidate[0]] if len(args.candidate) == 1 else blocked
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return int(any(blocked.values()))
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
