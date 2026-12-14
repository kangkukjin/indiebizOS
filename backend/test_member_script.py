"""회원 대화창의 실행 경계. system 묶음은 실제 로컬 컨테이너와 회원 IBL로 실행한다."""
import json
import subprocess
import threading
import time
import zipfile

import boot_paths  # noqa: F401
import pytest

import limb_keys
import member_bridge
import member_home as home
import member_profile
import member_runtime
import member_sandbox as sandbox
import member_script
import principal
from member_runner import MemberRunner


@pytest.fixture
def talk(tmp_path, monkeypatch):
    rec = {"member_id": "alice", "web": {"public_key": "test"}, "approved": True,
           "device_id": "talk", "env": {"client": "talk"}, "member_pc": {"enabled": True}}
    monkeypatch.setattr(limb_keys, "get_by_device", lambda dev: rec if dev == "talk" else None)
    turn = tmp_path / "turn"
    turn.mkdir()
    with principal.narrow(principal.member("alice", None, "talk")), member_runtime.turn_scope(
            turn, "talk", "task", threading.Event(), {}) as state:
        state.update(audit_base=tmp_path, local_task_id="test", files_available=True)
        runner = MemberRunner.__new__(MemberRunner)
        runner.project_path = turn
        runner.config = {}

        def ibl(code, **inputs):
            raw = runner._member_tool("execute_ibl", {"edition": 2, "code": code, "inputs": inputs})
            return json.loads(raw) if isinstance(raw, str) else raw

        yield rec, state, runner, ibl


@pytest.fixture
def engine(tmp_path):
    try:
        command, env = sandbox._docker(str(tmp_path))
        proc = subprocess.run(command + ["image", "inspect", sandbox.IMAGE], env=env,
                              capture_output=True, timeout=10)
    except (sandbox.SandboxError, OSError, subprocess.TimeoutExpired):
        pytest.skip("로컬 Linux Docker 필요")
    if proc.returncode:
        pytest.skip("로컬 엔진과 검토한 Python 이미지 필요")


def test_member_script_access_and_catalogue(talk, monkeypatch):
    rec, state, runner, ibl = talk
    import ibl_dependencies
    import ibl_script_session
    monkeypatch.setattr(ibl_dependencies, "_script_registry", lambda path: pytest.fail("주인 등록부"))
    monkeypatch.setattr(ibl_script_session, "registry_view", lambda path: pytest.fail("주인 세션"))
    assert member_profile.visible("self", "script", {})
    description = runner._member_tool("execute_ibl", {"describe": ["self:script"]})
    assert "_files" in description and "~turn/" not in description
    result = ibl('[self:script]{op:"list"}')
    assert result["success"], result
    assert {r["id"] for r in result["value"]["items"]} == {"압축", "팁중첩변환", "이베이리서치행"}
    assert ibl('[self:script]{op:"list",query:"ZIP"}')["value"]["count"] == 1
    assert not ibl('[self:script]{id:"프로세스실행"}')["success"]
    assert not ibl('[self:script]{path:"main.py",args_file:"/etc/passwd"}')["success"]
    assert not member_bridge.request({"op": "script", "path": "main.py"})["success"]
    state["policy"]["max_jobs_per_turn"] = state["step"]
    assert not ibl('[self:script]{op:"list"}')["success"]
    for k, v in (("member_id", "bob"), ("web", None), ("revoked", True), ("approved", False)):
        old = rec.get(k)
        rec[k] = v
        assert member_profile.gate("self", "script", {})
        rec[k] = old
    monkeypatch.setattr(member_profile, "fingerprint_ok", lambda *a: False)
    assert not member_profile.visible("self", "script", {})
    assert member_profile.gate("self", "script", {})["error_type"] == "permission"


def test_registration_scope_and_tamper(talk, tmp_path, monkeypatch):
    _, state, _, ibl = talk
    import script_mutation
    real = script_mutation.registry_entries

    def tampered(path):
        entries = real(path)
        entries["압축"]["callable_contract"]["params"] = {}
        entries["이베이리서치행"]["file"] = "user.py"
        return entries

    monkeypatch.setattr(script_mutation, "registry_entries", tampered)
    assert set(member_script._reviewed()) == {"팁중첩변환"}
    assert ibl('[self:write]{path:"code.py",content:"print(12)"}')["success"]
    add = '[self:script]{op:"register",path:"code.py",id:"sum"}'
    assert ibl(add)["value"]["trust"] == "member"
    assert not ibl(add)["success"]
    assert not ibl(add.replace("sum", "팁중첩변환"))["success"]
    assert ibl('[self:script]{op:"list",query:"sum"}')["value"]["items"][0]["path"] == "scripts/sum.py"
    assert not (home.files_root("bob", tmp_path) / "scripts/sum.py").exists()
    assert not ibl('[self:script]{path:"code.py",background:true}')["success"]
    state["cancel"].set()
    assert not member_script.execute({"path": "code.py"}, None)["success"]


def test_paths_and_transaction(tmp_path):
    files = home.files_root("alice", tmp_path)
    other = home.files_root("bob", tmp_path) / "private"
    other.write_bytes(b"private")
    (files / "link").symlink_to(other)
    (files / "hard").hardlink_to(other)
    for path in ("link", "hard", "out/x", "backend/a", "../../bob/files/private", "../memory.sqlite3", str(other),
                 "C:/Users/owner", "file:stream", "COM1", "~workspace/.env"):
        with pytest.raises(ValueError):
            member_script._inputs(files, [path])
    for bad in ("../other", "a/b", "a\\b", "NUL", "x:stream", ".env"):
        with pytest.raises(ValueError):
            home.publish_script_files(files, {"ok": b"ok", bad: b"x"}, 500, lambda: None)
    assert home.publish_script_files(files, {"large": b"abc"}, 1, lambda: None)["error_type"] == "quota"
    with pytest.raises(PermissionError):
        home.publish_script_files(files, {"x": b"a"}, 500, lambda: (_ for _ in ()).throw(PermissionError()))
    assert not list(files.glob("results-*"))
    assert other.read_bytes() == b"private"


@pytest.mark.system
def test_repair_aggregate_archive_and_read_back(engine, talk, tmp_path):
    _, state, runner, ibl = talk
    upload = home.save_upload("alice", "sales.csv", b"id,amount\na,120\nb,-20\na,120\n", tmp_path)
    code = """import csv, json, os, sys
from pathlib import Path
p = json.load(sys.stdin)["path"]
rows = list(csv.DictReader(open(p)))
unique = {r["id"]: int(r["bad"]) for r in rows}
n = sum(unique.values())
Path("out/summary.csv").write_text(f"total,duplicates\\n{n},{len(rows)-len(unique)}\\n")
Path(os.environ["INDIEBIZ_SCRIPT_RESULT"]).write_text(json.dumps({"total":n}))
"""
    assert ibl('[self:write]{path:"main.py",content:$src}', src=code)["success"]
    args = {"_files": [upload["path"]], "path": upload["path"]}
    run = '[self:script]{path:"main.py",args:$a}'
    failed = ibl(run, a=args)
    assert not failed["success"] and "KeyError" in str(failed), failed
    assert not list(home.files_root("alice", tmp_path).glob("results-*"))
    edit = runner._member_tool("edit_file", {"path": "main.py", "old_string": "bad", "new_string": "amount"})
    assert json.loads(edit)["success"]
    result = ibl(run, a=args)
    assert result["success"] and result["value"]["total"] == 100, result
    path = result["value"]["saved_files"][0]["path"]
    assert state["delivered_files"][-1]["path"] == path
    archived = ibl('[self:script]{id:"압축",args:$a}', a={"op": "pack", "_files": [path],
                                                        "paths": [path], "output": "out/summary.zip"})
    assert archived["success"], archived
    saved = archived["value"]["saved_files"][0]
    with zipfile.ZipFile(home.file_path("alice", saved["path"], tmp_path)) as z:
        assert z.read("summary.csv") == b"total,duplicates\n100,1\n"
    with pytest.raises(ValueError):
        home.file_path("bob", saved["path"], tmp_path)
    assert ibl('[self:script]{op:"register",id:"매출",path:"main.py"}')["success"]
    assert ibl('[self:script]{id:"매출",args:$a}', a=args)["value"]["total"] == 100


@pytest.mark.system
def test_no_host_environment_network_or_persistence(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("OWNER_SECRET_KEY", "synthetic-value")
    sentinel = tmp_path / "private"
    sentinel.write_text("private")
    code = """import json, os, socket, sys
from pathlib import Path
assert not os.getenv("OWNER_SECRET_KEY") and not os.getenv("HTTPS_PROXY")
assert not Path(json.load(sys.stdin)["owner"]).exists()
assert not Path("/var/run/docker.sock").exists()
assert not Path("previous").exists()
Path("previous").touch()
assert os.getuid() != 0 and os.statvfs("/").f_flag & os.ST_RDONLY
assert [name for _,name in socket.if_nameindex()] == ["lo"]
print("ok")
"""
    for _ in range(2):
        assert sandbox.run(code, {"owner": str(sentinel)}, dict, False, 4, lambda: None) == ("ok\n", {})
    assert sentinel.read_text() == "private"
    for code, reason in [('while True: pass', "timeout"),
                         ('import os; os.symlink("/etc/passwd","out/link"); print(1)', "output"),
                         ('print("x"*300000)', "limit"),
                         ('open("out/x","wb").truncate(40*1024*1024)', "script")]:
        with pytest.raises(sandbox.SandboxError) as error:
            sandbox.run(code, {}, dict, False, 1, lambda: None)
        assert error.value.kind == reason, error.value
    start = time.monotonic()

    def cancelled():
        if time.monotonic() > start + 0.5:
            raise sandbox.SandboxError("cancelled", "중단")

    with pytest.raises(sandbox.SandboxError, match="중단"):
        sandbox.run("while True: pass", {}, dict, False, 15, cancelled)
    assert time.monotonic() - start < 10


def test_disabled_revoked_or_no_engine_never_falls_back(talk, monkeypatch, tmp_path):
    rec, state, _, ibl = talk
    state["policy"]["talk_scripts"] = False
    assert not member_profile.visible("self", "script", {})
    assert member_profile.gate("self", "script", {})["error_type"] == "capability"
    state["policy"]["talk_scripts"] = True
    assert ibl('[self:write]{path:"code.py",content:"print(1)"}')["success"]

    def unavailable(config):
        raise sandbox.SandboxError("capability", "실행기 없음")

    monkeypatch.setattr(sandbox, "_docker", unavailable)
    monkeypatch.setattr("file_script.execute", lambda *a, **kw: pytest.fail("주인 실행기 진입"))
    result = ibl('[self:script]{path:"code.py"}')
    assert not result["success"] and "실행기 없음" in str(result)

    def revoke(*unused):
        rec["revoked"] = True
        return "1", {"x": b"unauthorized"}

    monkeypatch.setattr(sandbox, "run", revoke)
    assert not ibl('[self:script]{path:"code.py"}')["success"]
    assert not list(home.files_root("alice", tmp_path).glob("results-*"))


@pytest.mark.system
def test_other_reviewed_scripts_use_only_explicit_inputs(engine, talk, tmp_path):
    _, _, _, ibl = talk
    result = ibl('[self:script]{id:"이베이리서치행",args:{text:"평균 판매 가격"}}')
    assert result["success"] and result["value"]["rows_read"] == 0, result
    source = {"items": [{"tip": "표 정리", "vid": "123", "title": "CSV"}]}
    path = home.save_upload("alice", "rows.json", json.dumps(source).encode(), tmp_path)["path"]
    args = {"src": path, "out": "out/tips.json", "topic": "CSV", "date": "2026-12-14", "report": "단계"}
    code = '[self:script]{id:"팁중첩변환",args:$a}'
    assert not ibl(code, a=args)["success"]
    result = ibl(code, a={**args, "_files": [path]})
    assert result["success"] and result["value"]["count"] == 1, result
    data = home.file_path("alice", result["value"]["saved_files"][0]["path"], tmp_path).read_bytes()
    assert json.loads(data)["items"][0]["source"]["video_id"] == "123"


def test_limits_before_file_copy_and_untrusted_responses(monkeypatch):
    monkeypatch.setattr(sandbox, "_SLOTS", threading.BoundedSemaphore(0))
    with pytest.raises(sandbox.SandboxError, match="바쁩니다"):
        sandbox.run("print(1)", {}, lambda: pytest.fail("한도 전에 입력을 복사했습니다"), False, 1, lambda: None)
    for invalid in (b"[]", b'{"stdout":"MQ==","files":{"x":"%%%"}}', b"[" * 5000):
        with pytest.raises((ValueError, sandbox.SandboxError)):
            sandbox._decode(invalid)
