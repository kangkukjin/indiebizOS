"""선반 이동의 미리 보기·staging 관문과 공용 라이브러리 소유권."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_base_edition import blockers, references, staged_blockers
from iblbuild_derive import tool_requirements


def test_embedded_and_standalone_apps_block_demotions(tmp_path):
    data = tmp_path / "data"
    packages = data / "packages/installed/tools"
    lib = packages / "probe-lib"
    client = packages / "probe-ui"
    for path in (lib, client, data / "instruments", data / "idioms", data / "guides"):
        path.mkdir(parents=True)
    (data / "vocabulary_policy.yaml").write_text("version: 1\nstandard_nodes: []\nrequired_packages: {}")
    (data / "idioms/installed.json").write_text(json.dumps({"invoke": "invoke.ibl"}))
    (data / "idioms/invoke.ibl").write_text("[sense:sample]{}")
    (data / "guides/usage.md").write_text("[sense:sample]")
    (lib / "ibl_actions.yaml").write_text("node: sense\nactions: {sample: {description: probe}}")
    (client / "ibl_actions.yaml").write_text("node: sense\nactions: {opened: {app: {instrument: window, "
                                             "action: '[fn:invoke]{}'}}}")
    app = data / "instruments/desk.yaml"
    app.write_text("instrument: desk\naction: '[fn:invoke]{}'")
    report = references(tmp_path)
    assert set(report["consumers"]["probe-lib"]) == {"apps", "guides", "idioms"}
    blocked = blockers(report, {"probe-lib"})["probe-lib"]
    assert any("probe-ui/ibl_actions.yaml (window" in msg for msg in blocked)
    assert any("desk.yaml (desk" in msg for msg in blocked)
    moving = {"probe-lib", "probe-ui", "desk"}
    assert not any(blockers(report, moving).values())

    # 실제 index를 만들고, 스테이징 뒤에 수정한 소비자가 판정을 바꾸지 못하는지 확인한다.
    def git(*args):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=tmp_path, check=True,
                       capture_output=True)
    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@invalid", "-c", "commit.gpgSign=false",
        "commit", "-qm", "fixture")
    shelf = data / "packages/not_installed/tools"
    shelf.mkdir(parents=True)
    shutil.move(lib, shelf / lib.name)
    git("add", "-A")
    app.write_text("instrument: desk")
    assert any("desk.yaml (desk" in msg for msg in staged_blockers(tmp_path)["probe-lib"])
    shutil.move(client, shelf / client.name)
    dest = shelf / "desk"
    dest.mkdir()
    shutil.move(app, dest / app.name)
    git("add", "-A")
    assert not any(staged_blockers(tmp_path).values())


def test_requirement_owner_uses_distribution_name(tmp_path):
    backend = tmp_path / "backend"
    backend.mkdir()
    (backend / "requirements-core.txt").write_text("a-core>=2")
    (backend / "requirements-tools-shared.txt").write_text("Example.Lib>=1.2")
    package = tmp_path / "data/packages/installed/tools/demo/requirements.txt"
    package.parent.mkdir(parents=True)
    for entry in ("example_lib[extra]>=2", 'a_core; sys_platform == "darwin"'):
        package.write_text(entry)
        with pytest.raises(ValueError, match="중복 선언"):
            tool_requirements(tmp_path)
    package.write_text('private>=1; sys_platform == "darwin"')
    built = tool_requirements(tmp_path)
    assert "Example.Lib>=1.2" in built and package.read_text() in built and "a-core" not in built
