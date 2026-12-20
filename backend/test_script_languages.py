"""Wolfram files are native programs. Run the guide unchanged in all three modes."""
import boot_paths  # noqa: F401
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import capability_changes
import file_script
from test_capability_changes import body  # noqa: F401
from test_file_script import ibl  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
DATA = {"fixed": 12, "cost": 2, "price": 5}
REAL = pytest.mark.skipif(os.getenv("INDIEBIZ_TEST_WOLFRAM") != "1", reason="requires local Wolfram Engine")


def example():
    return (ROOT / "data/guides/wolfram.md").read_text().split("```wolfram\n")[1].split("```")[0]


@pytest.fixture
def cli(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("POSIX mock")
    command = tmp_path / "wolframscript"
    command.write_text("#!" + sys.executable + "\n" + '''
import json, sys, os
from pathlib import Path
assert sys.argv[1:3] == ["-local", "-file"] and len(sys.argv) == 5
source, data = map(Path, sys.argv[3:])
values = json.loads(data.read_text())
assert source.suffix == ".wl" and not sys.stdin.read()
result = json.dumps({"input": values, "source": source.read_text(), "path": str(data)})
if source.read_text() == "invalid":
    print("Syntax::sntx")
elif dest := os.getenv("INDIEBIZ_SCRIPT_RESULT"):
    Path(dest).write_text(result)
else:
    print(result)
''')
    command.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])


def test_registered_file_and_planner(body, cli, monkeypatch):
    root, ops = body
    source = root / "data/scripts/계산 파일.wl"
    source.write_text("original")
    plan = capability_changes.plan({"kind": "script", "operation": "add", "target": "model",
                                    "source": str(source)})
    assert plan["plan"]["expected"]["interpreter"] == "wolframscript"
    assert ops.op_register({"id": "model", "path": str(source)})["interpreter"] == "wolframscript"
    assert ops.op_list({"id": "model"})["items"][0]["runnable"]
    args = {"name": '한글 "x"\nQuit[]'}
    call = {"id": "model", "args": args, "_ibl_edition": 2}
    result = ops.op_run(call)
    assert result["success"], result
    assert result["value"]["input"] == args and not Path(result["value"]["path"]).exists()
    source.write_text("invalid")
    result = ops.op_run(call)
    assert not result["success"] and "JSON" in result["error"]
    monkeypatch.setattr(ops, "wolfram_path", lambda: None)
    assert not ops.op_list({"id": "model"})["items"][0]["runnable"]
    assert not ops.op_run(call)["success"]


def test_transient_files_and_replay(tmp_path, cli):
    work = tmp_path / "work"
    work.mkdir()
    (work / "other.py").write_text("pass")
    source = work / "분석.wl"
    source.write_text("first")
    (work / "helper.wl").write_text("helper")
    result = file_script.execute(source, b'{}', work)
    assert result["ok"] and set(result["meta"]["source_hashes"]) == {"분석.wl", "helper.wl"}
    source.write_text("invalid")
    assert file_script.reproduce(result["record"])["value"]["source"] == "first"
    assert file_script.execute(source, b'{}', work)["error"]["code"] == "RESULT_MISSING"


def test_turn_authoring_and_access(ibl, cli):
    import principal
    code = '[self:script]{path:"~turn/model.wl",args:{n:2}}'
    assert ibl('[self:write]{path:"~turn/model.wl",content:"first"}')["success"]
    assert ibl(code)["value"]["input"] == {"n": 2}
    assert ibl('[self:edit]{path:"~turn/model.wl",old_string:"first",new_string:"second"}')["success"]
    assert ibl(code)["value"]["source"] == "second"
    assert ibl('[self:edit]{path:"~turn/model.wl",old_string:"second",new_string:"invalid"}')["success"]
    failure = ibl(code)["diagnostic"]
    assert failure["code"] == "RESULT_MISSING"
    assert "Syntax::sntx" in failure["details"]["stdout_tail"]
    with principal.narrow(principal.Principal(kind="portal", id="foreign"), "test"):
        assert not ibl(code)["success"]


@pytest.mark.system
@REAL
def test_native_and_registered(body, monkeypatch):
    from ibl_v2_entry import handle_request
    root, ops = body
    source = root / "data/scripts/손익 분석.wl"
    source.write_text(example())
    data = root / "input.json"
    data.write_text(json.dumps(DATA))
    expected = json.loads(subprocess.check_output(
        ["wolframscript", "-local", "-file", str(source), str(data)], text=True, timeout=30))
    assert expected["verified"] and expected["items"] == [{"n": 4, "profit": 0}, {"n": 5, "profit": 3}]
    assert ops.op_register({"id": "model", "path": str(source)})["success"]
    result = handle_request({"edition": 2, "code": '[self:script]{id:"model",args:$d}',
                             "inputs": {"d": DATA}}, str(root))
    assert result["success"] and result["value"] == expected, result
    monkeypatch.setenv("INDIEBIZ_API_PORT", "0")
    job = ops.op_run({"id": "model", "args": DATA, "background": True, "_ibl_edition": 2})
    status = ops.op_status({"job_id": job["job_id"], "wait": 30})
    assert status["items"][0]["result"] == expected, status


@pytest.mark.system
@REAL
def test_turn_and_replay(ibl, tmp_path):
    code = (ROOT / "data/guides/wolfram.md").read_text().split("```ibl\n")[1].split("```")[0]
    out = ibl(code, {"본문": example()})
    assert out["success"] and out["value"] == [{"n": 5, "profit": 3}], out
    record = next((tmp_path / "transient").glob("*/executions/*/meta.json")).parent
    replay = subprocess.check_output([sys.executable, str(ROOT / "backend/file_script_cli.py"),
                                      str(record)], text=True, timeout=30)
    copied = Path(json.loads(replay)["record"])
    assert file_script.read_result(copied) == file_script.read_result(record)


def test_math_guide_discovery():
    from guide_registry import topic_map_text
    from ibl_routing import search_guide
    assert "wolfram.md" in topic_map_text()
    for query in ("반례", "손익분기점", "방정식 풀기", "매스매티카"):
        assert search_guide(query, {"read": False})["results"][0]["id"] == "wolfram"
