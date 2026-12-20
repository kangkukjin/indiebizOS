"""Exercise the registered local session. Only the CLI is simulated in mock tests."""
import hashlib
import importlib.util
import json
import os
import sys
from fractions import Fraction
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
from common.expression_ir import Fault, pack
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("wlworker", ROOT / "data/scripts/wolfram/worker.py")
worker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker)

WL = '''With[{v = 1/IBData["n"]},
  <|"Result" -> v, "Checks" -> {3 v == 1},
    "Rows" -> {<|"v" -> N[v]|>, <|"v" -> -N[v]|>},
    "Plot" -> Plot[v x, {x,0,1}]|>]'''
CALL = '[self:script]{id:"wolfram",args:{program:$wl,data:$data}}'
INPUT = {"wl": WL, "data": {"n": 3, "label": '한글 "a"\nQuit[]'}}
FAKE = r'''
import json, os, sys
from pathlib import Path
from PIL import Image
assert sys.argv[1] == "-file" and sys.argv[3] == "-local"
assert Path(sys.argv[2]).samefile(Path.cwd()/"driver.wl")
assert not os.getenv("WL_TEST_SECRET") and not sys.stdin.read()
data = json.loads(Path("data.json").read_text())
assert data["label"] == '한글 "a"\nQuit[]'
assert 'IBData["n"]' in Path("program.wl").read_text()
print("mock Print does not enter protocol")
v = 1/data["n"]
Image.new("RGB", (4, 4)).save("plot.png")
Path("result.wxf").write_bytes(b"8:mock")
Path("result.json").write_text(json.dumps(dict(
    version=1, kernel="mock", system="mock", state="evaluated", exact="1/3",
    approx=v, conditions="", unit="", rowCount=2, items=[{"v":v},{"v":-v}],
    checks=[True], messages=[], plot="ready", wxf=True)))
'''


@pytest.fixture
def registry(tmp_path):
    return load_registry(str(tmp_path))


def run(registry, code, inputs=INPUT):
    plan = compile_program(code, registry, inputs)
    assert not plan.issues, plan.report()
    return Runtime(plan, inputs).run()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("POSIX mock CLI")
    cli = tmp_path / "wolframscript"
    cli.write_text("#!" + sys.executable + "\n" + FAKE)
    cli.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("WL_TEST_SECRET", "not-for-child")


@pytest.mark.system
def test_registered_filter_export_and_expiry(registry, fake, tmp_path):
    code = '$r=' + CALL + '''
$negative=$r.items >> [table:filter]{where:($x)=>$x.v<0}
$p=$r.files >> [table:filter]{where:($x)=>$x.format=="PNG"}
$s=[self:script]{id:"wolfram",args:{artifact:$p[0].id,path:$dest}}
return {r:$r,negative:$negative,png:$p[0],saved:$s}'''
    out = run(registry, code, {**INPUT, "dest": str(tmp_path / "outputs" / "image.png")})
    assert out["success"], json.dumps(out.get("diagnostic"), ensure_ascii=False)
    v = out["value"]
    assert v["r"]["verified"] and v["r"]["exact"] == "1/3"
    assert v["r"]["run"]["kernel"] == "mock"
    assert v["negative"] == [{"v": -1 / 3}]
    assert [f["format"] for f in v["r"]["files"]] == ["WXF", "PNG"]
    blob = Path(v["saved"]["path"]).read_bytes()
    assert v["saved"]["saved"] and hashlib.sha256(blob).hexdigest() == v["png"]["sha256"]
    expired = run(registry, '[self:script]{id:"wolfram",args:{artifact:$a,path:"again.png"}}',
                  {"a": v["png"]["id"]})
    assert expired["diagnostic"]["code"] == "WL_ARTIFACT"


@pytest.mark.parametrize("extra", ['background:true', 'target:"elsewhere"', 'args_file:"x"'])
def test_local_only(registry, extra):
    rt = Runtime(compile_program(CALL[:-1] + "," + extra + "}", registry, INPUT), INPUT)
    assert not rt.run()["success"] and not rt.foreign_sessions


@pytest.mark.parametrize("kind", ["member", "portal", "anonymous", "body"])
def test_owner_only(registry, kind):
    import principal
    with principal.narrow(principal.Principal(kind=kind, id="foreign"), "test"):
        assert run(registry, CALL)["diagnostic"]["kind"] == "permission"


@pytest.mark.parametrize("args", [
    {"program": WL}, {"artifact": "x"}, {"program": WL, "data": {}, "seconds": 0},
    {"artifact": "x", "path": "p", "data": {}, "program": WL},
    {"program": WL, "data": {}, "kernel": "/somewhere"},
])
def test_contract(registry, args):
    code = "[self:script]" + json.dumps({"id": "wolfram", "args": args})
    rt = Runtime(compile_program(code, registry))
    assert not rt.run()["success"] and not rt.foreign_sessions


@pytest.mark.parametrize("state,checks,messages,expected", [
    ("evaluated", [], [], "unverified"), ("evaluated", [False], [], "check_failed"),
    ("evaluated", [True], ["warning"], "unverified"),
    ("evaluated", [True], [], "evaluated"), ("conditional", [True], [], "conditional"),
    ("unevaluated", [True], [], "unevaluated"),
])
def test_result(tmp_path, state, checks, messages, expected):
    w = worker.Worker()
    w.run = {}
    result = dict(version=1, kernel="fixture", system="fixture", state=state, exact="False",
                  conditions="", unit="", checks=checks, messages=messages, items=[], rowCount=0,
                  approx=None, wxf=True, plot="ready")
    (tmp_path / "result.json").write_text(json.dumps(result))
    (tmp_path / "plot.png").write_bytes(b"invalid")
    (tmp_path / "result.wxf").write_bytes(b"invalid")
    value = w.collect(tmp_path, 0)
    assert value["state"] == expected and value["verified"] == (expected == "evaluated")
    assert value["exact"] == "False" and len(value["file_errors"]) == 2


def test_idempotence_and_invalid_number(monkeypatch):
    w = worker.Worker()
    calls = []
    monkeypatch.setattr(w, "calculate", lambda args: calls.append(args) or {"exact": "2"})
    req = {"id": "same", "params": pack({"program": WL, "data": {}})}
    assert w.request(req) == w.request(req) and len(calls) == 1
    with pytest.raises(ValueError):
        worker.numbers({"$number": "rational", "digits": "1", "denominator": "0"})
    assert worker.numbers(2**80)["digits"] == str(2**80)


def test_protocol_errors(tmp_path):
    w = worker.Worker()
    w.log = "License expired"
    with pytest.raises(Fault, match="활성화"):
        w.collect(tmp_path, 1)
    w.log = ""
    with pytest.raises(Fault, match="없음"):
        w.collect(tmp_path, 0)
    for bad in ("{", '{"version":1,"version":2}', '{"x":NaN}'):
        (tmp_path / "result.json").write_text(bad)
        with pytest.raises(ValueError):
            w.collect(tmp_path, 0)


@pytest.mark.system
def test_timeout_reaps_child(tmp_path):
    import psutil
    cmd = [sys.executable, "-c", "import time,os;open('pid','w').write(str(os.getpid()));time.sleep(30)"]
    with pytest.raises(Fault) as error:
        worker.launch(cmd, tmp_path, 1)
    assert error.value.code == "WL_TIMEOUT"
    assert not psutil.pid_exists(int((tmp_path / "pid").read_text()))


@pytest.mark.system
@pytest.mark.skipif(os.getenv("INDIEBIZ_TEST_WOLFRAM") != "1", reason="requires activated local engine")
def test_real_kernel(registry):
    sample = run(registry, CALL, {**INPUT, "wl": WL.replace('3 v == 1', '3 v == 1, IBData["label"] == "한글 \\"a\\"\\nQuit[]"')})
    assert sample["success"], sample.get("diagnostic")
    value = sample["value"]
    assert value["exact"] == "1/3" and value["verified"]
    assert {f["format"] for f in value["files"]} == {"PNG", "WXF"}
    high = [53866, 17337, 19944, 53198, 17195, 17957]
    rest = [64984, 19166, 21686, 63732, 20685, 21330]
    program = '''Module[{b,e,l,c,f,m,gap,sol},
      {b,e,l,c,f,m} = IBData["rest"] + w IBData["high"];
      gap = 300 ((e+t(l-e))/b - (f+t(m-f))/c);
      sol = Reduce[0<=w<=1 && 0<=t<=1 && gap>0,{w,t},Reals];
      <|"Result"->sol, "Checks"->{(gap /. {w->1,t->1})==119121570/27794261},
        "Rows"->Flatten[Table[<|"v"->N[gap /. {w->i/10,t->j/10}]|>,
                           {i,0,10},{j,0,10}],1]|>]'''
    out = run(registry, CALL, {"wl": program, "data": {"high": high, "rest": rest}})
    assert out["success"], json.dumps(out.get("diagnostic"), ensure_ascii=False)
    value = out["value"]
    assert value["verified"] and len(value["items"]) == 121
    for index, row in enumerate(value["items"]):
        i, j = divmod(index, 11)
        b, e, l, c, f, m = [10*r+i*h for r, h in zip(rest, high)]
        expected = 30 * (Fraction((10-j)*e+j*l, b) - Fraction((10-j)*f+j*m, c))
        assert row["v"] == pytest.approx(expected, abs=1e-9)


def test_large_table_and_artifact_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "PART", 12)
    w = worker.Worker()
    w.run = {}
    rows = [{"x": j} for j in range(5)]
    data = json.dumps(rows).encode()
    (tmp_path / "rows.json").write_bytes(data)
    result = dict(version=1, kernel="fixture", system="fixture", state="evaluated", exact="x",
                  conditions="", unit="", checks=[True], messages=[], items=rows[:1], rowCount=5,
                  approx=None, wxf=False, plot="none")
    (tmp_path / "result.json").write_text(json.dumps(result))
    value = w.collect(tmp_path, 0)
    assert value["state"] == "partial" and not value["verified"] and value["truncated"]
    assert value["rowCount"] == 5 and value["columns"] == ["x"]
    files = value["files"]
    assert len(files) > 1 and all(f["totalHash"] == worker.digest(data) for f in files)
    assert b"".join(w.blobs[f["id"]] for f in files) == data


def test_restricted_owner(registry):
    from thread_context import set_allowed_nodes, get_allowed_nodes
    old = get_allowed_nodes()
    try:
        set_allowed_nodes({"self", "others", "table"})
        assert run(registry, CALL)["diagnostic"]["code"] == "LOCAL_CODE_PERMISSION"
    finally:
        set_allowed_nodes(old)
