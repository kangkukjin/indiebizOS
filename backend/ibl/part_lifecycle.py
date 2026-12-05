"""선반·공유 파일에서 들인 부품만 변경한다. 원장과 사전은 같은 변경에서 복구한다."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from contextlib import contextmanager

from edition_parts import build_overlay, overlay_path, parts_directory, shelf
import runtime_utils
from vocabulary_lifecycle import HUMAN_AUTHORITY
from vocabulary_state import (LOCK, inventory, invalidate_inventory, read_state,
                              selection_lock, valid_id, write_state)


def refresh():
    from ibl_routing import invalidate_runtime_caches
    invalidate_inventory()
    if runtime_utils.in_generation():
        return  # 봉인 워커의 카탈로그는 다음 세대가 읽는다.
    failures = invalidate_runtime_caches()
    if failures:
        raise RuntimeError("캐시 갱신 실패: " + ", ".join(failures))


def _publish(path, payload):
    from vocabulary_import import _atomic_write
    if payload is None:
        path.unlink(missing_ok=True)
    else:
        _atomic_write(path, payload)


def _prepare(source, destination):
    # 저장소 선반에는 설치 캐시·개인 설정이 함께 있을 수 있다. 배포 파일만 복사한다.
    git = shutil.which("git")
    tracked = subprocess.run([git, "-C", str(source), "ls-files", "-z", "--", "."],
                             capture_output=True, check=False) if git else None
    if tracked and tracked.returncode == 0 and tracked.stdout:
        destination.mkdir()
        for raw in tracked.stdout.split(b"\0"):
            if not raw:
                continue
            name = os.fsdecode(raw)
            target = destination / name
            if (source / name).is_symlink() or not (source / name).resolve().is_relative_to(source.resolve()):
                raise ValueError(f"선반의 외부 파일 링크: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, target)
    else:
        for path in source.rglob("*"):
            if path.is_symlink():
                raise ValueError(f"부품에 링크가 있습니다: {path.name}")
        shutil.copytree(source, destination, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "node_modules", ".DS_Store", ".git", ".venv", ".libraries"))
    requirements = destination / "requirements.txt"
    if requirements.is_file() and requirements.read_text(encoding="utf-8").strip():
        from part_libraries import install_libraries
        install_libraries(destination, requirements)

    files = sorted(p.relative_to(destination).as_posix() for p in destination.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts)
    (destination / ".installed-files.json").write_text(json.dumps(files), encoding="utf-8")


def _preserve_outputs(package, root):
    receipt = package / ".installed-files.json"
    if not receipt.is_file():
        raise ValueError(f"설치 파일 목록을 확인할 수 없습니다: {package.name}")
    installed = set(json.loads(receipt.read_bytes())) | {receipt.name}
    storage = Path(root) / "data/part_state" / package.name / "files"
    for path in package.rglob("*"):
        rel = path.relative_to(package)
        if rel.as_posix() in installed or "__pycache__" in rel.parts or not path.is_file():
            continue
        if path.is_symlink():
            raise ValueError(f"사용자 파일 링크를 보존할 위치를 확인하세요: {rel}")
        saved = storage / rel
        saved.parent.mkdir(parents=True, exist_ok=True)
        _publish(saved, path.read_bytes())


def _verify_removal(root, removed_words, removed_apps):
    # 진행 중인 호출은 봉인된 사전을 끝까지 읽는다. 새 몸의 독자는 별도 프로세스다.
    backend = Path(__file__).resolve().parents[1]
    env = {**os.environ, "INDIEBIZ_BASE_PATH": str(root), "PYTHONPATH": str(backend)}
    env.pop("INDIEBIZ_CODE_ROOT", None)
    result = subprocess.run(
        [sys.executable, "-c", "import boot_paths; from part_removal_check import main; main()"],
        cwd=backend, env=env, input=json.dumps([sorted(removed_words), sorted(removed_apps)]),
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode:
        raise ValueError("제거 뒤 표면 검사 실패: " + result.stderr.strip()[-3000:])


def transact(root, sources, removals=(), *, active=True):
    """호출자는 파일·원장 잠금을 소유한다. 준비는 최종 이름 밖에서 끝낸다."""
    directory = parts_directory(root)
    overlay = overlay_path(root)
    from part_references import app_sources
    base_apps = set()
    for file in (Path(root) / "data/instruments").glob("*.yaml"):
        from yaml_content import load_yaml
        app = load_yaml(file.read_text()) or {}
        if isinstance(app, dict) and app.get("instrument"):
            base_apps.add(app["instrument"])
    existing_apps = base_apps.copy()
    removed_apps = set()
    for pid, entry in inventory(root)["packages"].items():
        names = removed_apps if pid in removals else existing_apps
        names.update(name for name, _ in app_sources(entry["path"]))
    for pid, source in sources.items():
        if not (source / "tool.json").is_file() and (source / (pid + ".yaml")).is_file() and pid in existing_apps:
            raise ValueError(f"앱 ID 충돌: {pid}")
        existing_apps.update(name for name, _ in app_sources(source))
    removed_apps.difference_update(existing_apps)
    before = copy.deepcopy(read_state(root))
    previous = overlay.read_bytes() if overlay.is_file() else None
    after = copy.deepcopy(before)
    moved, added = [], []
    stage = Path(tempfile.mkdtemp(prefix=".change-", dir=directory))
    journal = stage / ".transaction.json"
    try:
        for pid, source in sources.items():
            if (directory / valid_id(pid)).exists():
                raise ValueError(f"이미 들여온 부품: {pid}")
            _prepare(source, stage / pid)
            saved = Path(root) / "data/part_state" / pid / "files"
            if saved.is_dir():
                for p in saved.rglob("*"):
                    dest = stage / pid / p.relative_to(saved)
                    if p.is_file() and not dest.exists():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, dest)
        _publish(journal, json.dumps({"original": before, "added": list(sources), "removed": list(removals),
                                      "overlay": previous.decode() if previous is not None else None}).encode())
        try:
            for pid in removals:
                _preserve_outputs(directory / valid_id(pid), root)
                os.replace(directory / valid_id(pid), stage / pid)
                moved.append(pid)
                after["active"].pop(pid, None)
                after.get("desktop", {}).get("placements", {}).pop(pid, None)
                for profile in after.get("profiles", {}).values():
                    profile.get("active", {}).pop(pid, None)
            for pid in sources:
                os.replace(stage / pid, directory / pid)
                added.append(pid)
                after["active"][pid] = active.get(pid, True) if isinstance(active, dict) else active
            for name in removed_apps:
                after.get("apps", {}).pop(name, None)
            invalidate_inventory()
            from edition_parts import declarations
            remaining = inventory(root)
            doc = build_overlay(root, Path(root) / "data/ibl_nodes.yaml")
            removed_words = {f"{node}:{word}" for pid in removals
                             for node, group in declarations(stage / pid).items() for word in group["actions"]}
            residue = removed_words.intersection(remaining["actions"])
            if residue:
                raise ValueError("제거 뒤 사전에 남은 낱말: " + ", ".join(sorted(residue)))
            _publish(overlay, json.dumps(doc, ensure_ascii=False, sort_keys=True).encode() if doc else None)
            after["revision"] += 1
            write_state(after, root)
            refresh()
            if removals:
                _verify_removal(root, removed_words, removed_apps)
            from runtime_utils import in_generation
            if in_generation():
                from restart_protocol import request
                request(root, "어휘 부품 설치 상태 변경")
        except BaseException:
            for pid in reversed(added):
                os.replace(directory / pid, stage / pid)
            for pid in reversed(moved):
                os.replace(stage / pid, directory / pid)
            _publish(overlay, previous)
            write_state(before, root)
            refresh()
            journal.unlink()
            raise
        journal.unlink()
    finally:
        if not journal.exists():
            shutil.rmtree(stage)


@contextmanager
def change_lock(root):
    directory = parts_directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    with selection_lock(root):
        for stage in sorted(directory.glob(".change-*")):
            journal = stage / ".transaction.json"
            if journal.is_file():
                pending = json.loads(journal.read_bytes())
                for pid in pending["added"]:
                    target = directory / valid_id(pid)
                    if target.exists() and not (stage / pid).exists():
                        os.replace(target, stage / pid)
                for pid in pending["removed"]:
                    saved = stage / valid_id(pid)
                    if saved.exists():
                        os.replace(saved, directory / pid)
                old_overlay = pending["overlay"]
                _publish(overlay_path(root), old_overlay.encode() if old_overlay is not None else None)
                write_state(pending["original"], root)
                refresh()
            shutil.rmtree(stage)
        yield


def change_part(pid, install, *, authority=None, cascade=False):
    valid_id(pid)
    if authority is not HUMAN_AUTHORITY:
        return {"success": False, "status": "human_required", "package_id": pid,
                "message": "런처에서 부품 설치 또는 제거를 선택하세요."}
    root = Path(runtime_utils.get_base_path())
    from edition_parts import source_parts
    with LOCK, source_parts(), change_lock(root):
        owned = inventory(root)["packages"]
        if install:
            if pid in owned:
                return {"success": True, "status": "already_owned", "package_id": pid}
            available = shelf(root)
            if pid not in available:
                raise ValueError(f"선반에 없는 부품: {pid}")
            from part_references import install_sources
            sources = install_sources(pid, available, owned, root)
            transact(root, sources)
            return {"success": True, "status": "installed", "package_id": pid, "installed": list(sources)}
        if pid not in owned:
            return {"success": True, "status": "absent", "package_id": pid}
        if owned[pid]["location"] != "part":
            raise ValueError("기본 묶음은 끌 수 있습니다. 제거는 들여온 부품에만 적용됩니다.")
        from part_references import removal_plan
        plan = removal_plan(pid, root)
        if plan["base_dependents"] or (plan["dependents"] and not cascade):
            return {**plan, "success": False, "status": "dependents", "package_id": pid}
        transact(root, {}, [*plan["dependents"], pid])
        return {"success": True, "status": "removed", "package_id": pid, **plan}


def yield_to_base():
    """기본으로 올라온 묶음과 id가 같은 부품을 치우고, 부품 사전을 남은 부품에 맞춘다.

    기본이 이긴다: 선택(켜짐·배치·프로파일)은 그대로 두어 기본 묶음이 이어받는다.
    부품 폴더에 쓰면서 생긴 파일은 다음 설치가 되찾는 자리(data/part_state)에 보존한다.
    """
    from edition_parts import part_directories, source_parts
    root = Path(runtime_utils.get_base_path())
    if not (root / "data/parts").is_dir():
        return []
    with LOCK, source_parts(), change_lock(root):
        directory = parts_directory(root)
        overlay = overlay_path(root)
        retired = list(part_directories(root, superseded=True))
        fresh = build_overlay(root, root / "data/ibl_nodes.yaml")
        payload = json.dumps(fresh, ensure_ascii=False, sort_keys=True).encode() if fresh else None
        # 바이트로 견준다 — 읽어 들인 값끼리 견주면 표기 차이만으로 부팅마다 다시 쓰고 재기동을 청한다.
        if not retired and (overlay.read_bytes() if overlay.is_file() else None) == payload:
            return []
        for package in retired:
            try:
                _preserve_outputs(package, root)
                stage = Path(tempfile.mkdtemp(prefix=".change-", dir=directory))
                os.replace(package, stage / package.name)
                shutil.rmtree(stage)
            except ValueError:
                # 설치 영수증이 없으면 어느 파일이 사용자의 것인지 가릴 수 없다 — 폴더째 보존한다.
                kept = root / "data/part_state" / package.name / "superseded"
                kept.parent.mkdir(parents=True, exist_ok=True)
                if kept.exists():
                    shutil.rmtree(kept)
                os.replace(package, kept)
        _publish(overlay, payload)
        state = copy.deepcopy(read_state(root))
        state["revision"] += 1
        write_state(state, root)
        refresh()
        if runtime_utils.in_generation():
            from restart_protocol import request
            request(root, "기본으로 올라온 부품 정리")
        return [package.name for package in retired]


def recover_previous_parts():
    """이전 가져오기 영수증이 있는 몸에서만 설치 위치를 한 번 이관한다."""
    from edition_parts import source_parts
    from vocabulary_state import state_path
    from vocabulary_archive import safe_name, digest
    root = Path(runtime_utils.get_base_path())
    state_file = state_path(root)
    shelf_root = root / "data/packages/not_installed/tools"
    pending = parts_directory(root)
    if not state_file.is_file() or (not shelf_root.is_dir() and not next(pending.glob(".change-*"), None)):
        return
    with LOCK, source_parts(), change_lock(root):
        state = read_state(root)
        legacy = root / "data/packages/not_installed/tools"
        for pid in state["active"]:
            source = legacy / valid_id(pid)
            receipt = source / "manifest.json"
            if not receipt.is_file():
                continue
            meta = json.loads(receipt.read_bytes())
            if meta.get("format") != "iblpack" or not meta.get("content_sha256") or meta.get("id") != pid:
                continue
            # 배포자가 추적하는 선반 원본은 개인 가져오기 파일과 구분한다.
            git = shutil.which("git")
            if git and (root / ".git").exists() and subprocess.run(
                    [git, "-C", str(root), "ls-files", "--error-unmatch", "--", str(receipt.relative_to(root))],
                    capture_output=True).returncode == 0:
                continue
            saved = root / "data/part_state" / pid / "legacy-import"
            if saved.exists():
                continue
            held = inventory(root)["packages"].get(pid)
            if held and held["manifest"].get("content_sha256") != meta["content_sha256"]:
                raise ValueError(f"이전 설치와 보유 부품의 ID 충돌: {pid}")
            if not held:
                with tempfile.TemporaryDirectory(prefix="iblpack-migrate-") as work:
                    incoming = Path(work) / pid
                    incoming.mkdir()
                    for name, expected in meta["files"].items():
                        old = source / safe_name(name)
                        if not old.resolve().is_relative_to(source.resolve()) or digest(old.read_bytes()) != expected:
                            raise ValueError(f"이전 부품의 파일 지문 불일치: {pid}/{name}")
                        target = incoming / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(old, target)
                    for name in ("manifest.json", "tool.json"):
                        if (source / name).is_file():
                            shutil.copy2(source / name, incoming / name)
                    transact(root, {pid: incoming}, active=state["active"][pid])
            # 이전 폴더 전체를 보존하고 개인 파일은 새 부품에서도 같은 상대 경로로 읽는다.
            package = parts_directory(root) / pid
            for old in source.rglob("*"):
                rel = old.relative_to(source)
                if old.is_symlink() or "__pycache__" in rel.parts or not old.is_file():
                    continue
                target = package / rel
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(old, target)
            saved.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, saved)
