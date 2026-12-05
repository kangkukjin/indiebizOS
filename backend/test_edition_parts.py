"""기본판에 파일을 쓰지 않는 부품 왕복과 가용성 계약."""
import hashlib
import os
import shutil
import stat
import sys
import subprocess
from pathlib import Path

import pytest

from vocabulary_lifecycle import HUMAN_AUTHORITY
import vocabulary_state as state

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def body(tmp_path, monkeypatch):
    import runtime_utils
    import ibl_routing
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.delenv("INDIEBIZ_CODE_ROOT", raising=False)
    monkeypatch.setattr(ibl_routing, "invalidate_runtime_caches", lambda: [])
    data = tmp_path / "data"
    data.mkdir()
    for filename in ("ibl_nodes.yaml", "vocabulary_policy.yaml"):
        shutil.copyfile(ROOT / "data" / filename, data / filename)
    (data / "packages").symlink_to(ROOT / "data/packages", target_is_directory=True)
    state.invalidate_inventory()
    return tmp_path


from edition_parts import shelf


def _tracked_snapshot(root):
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).split(b"\0")
    result = {}
    for raw in filter(None, names):
        name = os.fsdecode(raw)
        path = root / name
        if path.is_symlink():
            value = os.readlink(path)
        else:
            with path.open("rb") as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                value = digest.digest()
        result[name] = (stat.S_IFMT(path.lstat().st_mode), path.lstat().st_mode & 0o111, value)
    return result


def test_shelf_roundtrip(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from check_base_edition import copy_base, isolated_env
    body = tmp_path / "body"
    body.mkdir()
    for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
        monkeypatch.delenv(key, raising=False)
    copy_base(ROOT, body, include_shelf=True)
    # 임시 Git의 기준은 현재 변경까지 포함한 배포 파일이다. 정본 객체·인덱스는 공유하지 않는다.
    subprocess.run(["git", "init", "-q"], cwd=body, check=True)
    subprocess.run(["git", "add", "--force", "."], cwd=body, check=True)
    subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@invalid",
                    "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgSign=false",
                    "commit", "-qm", "roundtrip baseline"], cwd=body, check=True)
    env = {**isolated_env(body), "INDIEBIZ_RUNTIME_STATE_DIR": str(tmp_path / "run")}
    subprocess.run([sys.executable, "-c",
                    "import boot_paths; from test_edition_parts import check_roundtrip; check_roundtrip()"],
                   cwd=body / "backend", env=env, check=True)


def check_roundtrip():
    from package_manager import package_manager
    from vocabulary_archive import pack
    from vocabulary_import import import_package
    from routing_system import register_all
    import yaml

    body = ROOT
    register_all()
    baseline = _tracked_snapshot(body)
    def assert_clean():
        assert subprocess.check_output(["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=body) == b""
        current = _tracked_snapshot(body)
        differences = {p for p in baseline.keys() | current.keys() if baseline.get(p) != current.get(p)}
        assert not differences, sorted(differences)

    assert_clean()
    app_id = "edition-roundtrip-app"
    app = {"instrument": app_id, "edition": 2, "icon": "★", "name": "검사",
           "modes": [{"name": "보기", "buttons": [{"label": "보기", "action": "return 1"}]}]}
    packet = pack({"id": app_id, "kind": "app", "version": "1.0"},
                  {app_id + ".yaml": yaml.safe_dump(app).encode()})
    for pid in [*sorted(shelf(body)), app_id]:
        assert pid not in state.inventory()["packages"]
        if pid == app_id:
            assert import_package(packet)["status"] == "sleeping"
        else:
            assert package_manager.install_package(pid, authority=HUMAN_AUTHORITY)["success"]
            assert state.is_active(pid)
        assert state.package_path(pid) == body / "data/parts" / pid
        assert_clean()
        assert package_manager.remove_package(pid, authority=HUMAN_AUTHORITY)["success"]
        assert pid not in state.inventory()["packages"] and pid not in state.read_state()["active"]
        assert not (body / "data/parts" / pid).exists()
        assert_clean()


def test_base_removal_preserves_files_and_selection(body):
    from package_manager import package_manager
    before = state.is_active("web")
    with pytest.raises(ValueError, match="기본"):
        package_manager.remove_package("web", authority=HUMAN_AUTHORITY)
    assert state.is_active("web") == before
    assert state.package_path("web").is_dir()

def test_private_files_survive_repeated_removal(body):
    from package_manager import package_manager as manager
    if "nodejs" not in shelf(body):
        pytest.skip("선반 미동봉 몸")
    for value in ("first", "edited"):
        manager.install_package("nodejs", authority=HUMAN_AUTHORITY)
        note = state.package_path("nodejs") / "note.txt"
        if value == "edited":
            assert note.read_text() == "first"
        note.write_text(value)
        assert manager.remove_package("nodejs", authority=HUMAN_AUTHORITY)["success"]
    assert (body / "data/part_state/nodejs/files/note.txt").read_text() == "edited"


def test_companions_and_failure_are_atomic(body, monkeypatch):
    from part_lifecycle import change_part
    from edition_parts import overlay_path
    shelf = body / "fixtures"
    app = shelf / "extra-app"
    lib = shelf / "extra-lib"
    app.mkdir(parents=True)
    lib.mkdir()
    (lib / "ibl_actions.yaml").write_text("node: sense\nactions: {extra_probe: {description: probe}}")
    (app / "extra-app.yaml").write_text("instrument: extra-app\nname: App\naction: '[sense:extra_probe]{}'")
    monkeypatch.setattr("part_lifecycle.shelf", lambda root: {p.name: p for p in (lib, app)})
    result = change_part(app.name, True, authority=HUMAN_AUTHORITY)
    assert set(result["installed"]) == {app.name, lib.name}
    before = overlay_path(body).read_bytes()
    assert change_part(lib.name, False, authority=HUMAN_AUTHORITY)["dependents"] == [app.name]
    assert overlay_path(body).read_bytes() == before
    assert change_part(lib.name, False, cascade=True, authority=HUMAN_AUTHORITY)["success"]
    assert not overlay_path(body).exists()
    (lib / "ibl_actions.yaml").write_text("node: table\nactions: {filter: {description: conflict}}")
    with pytest.raises(ValueError, match="충돌"):
        change_part(lib.name, True, authority=HUMAN_AUTHORITY)
    assert lib.name not in state.inventory()["packages"]


def test_new_overlay_refreshes_teaching_and_preserves_agent_nodes(body, monkeypatch):
    import json
    import ibl_access
    import node_registry
    from edition_parts import overlay_path

    monkeypatch.setattr(ibl_access, "_get_nodes_path", lambda: body / "data/ibl_nodes.yaml")
    monkeypatch.setattr(node_registry, "_get_base_path", lambda: body)
    monkeypatch.setattr(node_registry, "_agent_node_cache", None)
    monkeypatch.setattr(node_registry, "map_tools_to_capabilities", lambda _: [])
    projects = body / "projects/example"
    projects.mkdir(parents=True)
    (projects / "agents.yaml").write_text("agents: [{id: writer, name: Writer}]")
    key = "edition_probe"
    assert key not in ibl_access.load_nodes_raw()["nodes"]["sense"]["actions"]
    overlay = overlay_path(body)
    overlay.parent.mkdir()
    overlay.write_text(json.dumps({"sense": {"actions": {key: {"description": "probe"}}}}))
    assert key in ibl_access.load_nodes_raw()["nodes"]["sense"]["actions"]
    assert len(node_registry._load_agent_nodes()) == 1
    overlay.unlink()
    assert key not in ibl_access.load_nodes_raw()["nodes"]["sense"]["actions"]


def test_sealed_reader_and_live_editor_keep_separate_inventories(body, monkeypatch):
    from edition_parts import source_parts
    generation = body / "sealed"
    (generation / "data/parts/old-part").mkdir(parents=True)
    (body / "data/parts/new-part").mkdir(parents=True)
    monkeypatch.setenv("INDIEBIZ_CODE_ROOT", str(generation))
    with state.inventory_scope(pinned=True):
        assert set(state.inventory(body)["packages"]) == {"old-part"}
        with source_parts():
            assert set(state.inventory(body)["packages"]) == {"new-part"}
        assert set(state.inventory(body)["packages"]) == {"old-part"}

def test_residual_prompt_rolls_back_real_removal(body, monkeypatch):
    from edition_parts import overlay_path
    from part_lifecycle import change_part
    source = body / "fixtures/edition-lib"
    source.mkdir(parents=True)
    (source / "ibl_actions.yaml").write_text("node: sense\nactions: {edition_probe: {description: probe}}")
    monkeypatch.setattr("part_lifecycle.shelf", lambda _: {source.name: source})
    assert change_part(source.name, True, authority=HUMAN_AUTHORITY)["success"]
    before = state.state_path(body).read_bytes(), overlay_path(body).read_bytes()
    prompt = body / "data/common_prompts/fragments/12_ibl_only.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("  sense:edition_probe :: stale entry")
    with pytest.raises(ValueError, match="소개.*sense:edition_probe"):
        change_part(source.name, False, authority=HUMAN_AUTHORITY)
    assert (state.state_path(body).read_bytes(), overlay_path(body).read_bytes()) == before
    assert state.package_path(source.name).is_dir()
    assert not list((body / "data/parts").glob(".change-*"))
    prompt.unlink()
    assert change_part(source.name, False, authority=HUMAN_AUTHORITY)["success"]


def test_all_rendered_surfaces_report_stale_consumers(body, monkeypatch):
    import part_removal_check as check
    monkeypatch.setattr(check, "get_base_path", lambda: body)
    definitions = {"outer": "[fn:inner]{}", "inner": "[sense:edition_probe]{}"}
    monkeypatch.setattr(check, "functions", lambda _: definitions)
    monkeypatch.setattr("part_references.functions", lambda _: definitions)
    catalog = {"nodes": {"sense": {"actions": {"edition_probe": {}}}}}
    monkeypatch.setattr(check, "load_nodes_raw", lambda: catalog)
    monkeypatch.setattr(check, "load_nodes_installed", lambda: {"nodes": {}})
    monkeypatch.setattr(check, "build_environment", lambda compact: "[sense:edition_probe]")
    monkeypatch.setattr(check, "idioms_map", lambda _: "[fn:outer]")
    monkeypatch.setattr(check, "_derive_instruments", lambda: {"instruments": [{"id": "renamed-app"}]})
    guides = body / "data/guides"
    guides.mkdir()
    (guides / "only.md").write_text("[fn:outer]")
    (guides / "mixed.md").write_text("[fn:outer] [table:filter]")
    monkeypatch.setattr(check, "topic_guides", lambda _: {"topic": ["only.md", "mixed.md"]})
    found = check.residues({"sense:edition_probe"}, {"renamed-app"})
    assert set(found) == {"사전", "소개", "짧은 소개", "관용구 지도", "앱 목록", "가이드 목차"}
    assert found["앱 목록"] == ["renamed-app"] and found["가이드 목차"] == ["only.md"]
    assert "outer" in found["관용구 지도"]


def test_teaching_drops_sentences_that_only_name_an_absent_word(body, monkeypatch):
    # 소개 글이 낱말을 호출 꼴이 아니라 이름만으로 가리켜도("…은 sense:crawl."), 그 낱말이 없으면 문장째 빠진다.
    import part_references
    from ibl_access import _available_teaching
    from vocabulary_lifecycle import set_package_active
    text = ("URL에서 파일을 받는다. HTML 본문 추출은 sense:crawl. 읽은 값은 self:read로 넘긴다. "
            "영상은 engines:shelved. (구 engines:nothere 흡수.)")
    monkeypatch.setattr(part_references, "shelf_words", lambda root: frozenset())
    assert _available_teaching(text) == text
    set_package_active("web", False, authority=HUMAN_AUTHORITY)
    monkeypatch.setattr(part_references, "shelf_words", lambda root: frozenset({"engines:shelved"}))
    # 꺼진 묶음의 낱말과 선반의 낱말을 가리킨 문장만 빠진다. 조사가 붙은 이름과 어디에도 없는 옛 이름은 그대로다.
    assert _available_teaching(text) == ("URL에서 파일을 받는다. 읽은 값은 self:read로 넘긴다. "
                                         "(구 engines:nothere 흡수.)")


def test_folders_without_declarations_are_not_units(body):
    # 넣고 빼는 단위는 어휘 묶음과 앱이다. 낱말·도구를 선언하지 않는 확장 폴더는 스위치를 갖지 않는다.
    marks = ("tool.json", "ibl_actions.yaml", "handler.py", "manifest.json")
    bare = {p.name for p in (ROOT / "data/packages/installed/extensions").iterdir()
            if p.is_dir() and not any((p / name).is_file() for name in marks)}
    assert bare and not bare & set(state.inventory(body)["packages"])


def test_base_package_wins_over_same_part(body):
    # 부품으로 들여 쓰던 묶음이 기본으로 올라오면 기본이 이긴다: 죽지 않고, 부품은 물러나고, 선택은 그대로다.
    import json
    from edition_parts import declarations, load_catalog, overlay_path, parts_directory
    from part_lifecycle import yield_to_base
    from vocabulary_policy import required_packages
    pid = next(p for p, entry in sorted(state.inventory(body)["packages"].items())
               if entry["location"] == "installed" and p not in required_packages(body)
               and (entry["path"] / "ibl_actions.yaml").is_file())
    part = parts_directory(body) / pid
    shutil.copytree(ROOT / "data/packages/installed/tools" / pid, part,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    files = sorted(p.relative_to(part).as_posix() for p in part.rglob("*") if p.is_file())
    (part / ".installed-files.json").write_text(json.dumps(files))
    (part / "notes.txt").write_text("쓰면서 생긴 파일")
    # 부품이던 때의 사전이 그대로 남아 있다 — 같은 낱말이 이제 기본 사전에도 있다.
    overlay_path(body).write_text(json.dumps(
        {node: {"actions": group["actions"]} for node, group in declarations(part).items()}, default=str))
    state.invalidate_inventory()
    before = state.read_state(body)["active"][pid]
    assert state.inventory(body)["packages"][pid]["location"] == "installed"
    load_catalog(body / "data/ibl_nodes.yaml")
    assert yield_to_base() == [pid]
    assert not part.exists() and not overlay_path(body).exists()
    assert (body / "data/part_state" / pid / "files/notes.txt").read_text() == "쓰면서 생긴 파일"
    assert state.inventory(body)["packages"][pid]["location"] == "installed"
    assert state.read_state(body)["active"][pid] == before
    assert yield_to_base() == []


def test_node_list_counts_words_of_installed_parts(body, monkeypatch):
    """노드 목록의 낱말 수는 실행기가 읽는 사전(기본 + 들인 부품)에서 센다."""
    import asyncio
    import json
    import api_packages
    import ibl_access
    from edition_parts import overlay_path

    monkeypatch.setattr(ibl_access, "_get_nodes_path", lambda: body / "data/ibl_nodes.yaml")

    def sense_count():
        rows = asyncio.run(api_packages.get_ibl_nodes())["nodes"]
        return next(row["action_count"] for row in rows if row["id"] == "sense")

    before = sense_count()
    overlay = overlay_path(body)
    overlay.parent.mkdir()
    overlay.write_text(json.dumps({"sense": {"actions": {"edition_probe": {"description": "probe"}}}}))
    assert sense_count() == before + 1
