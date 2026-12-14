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


REVIEWED = {"압축", "팁중첩변환", "이베이리서치행", "이미지변환", "보고서HTML", "연구판단보기",
            "한달장사", "코드조사범위", "일감표본조회", "폴더용량", "야후옥션낙찰", "잔여추정"}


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
        proc = subprocess.run(command + ["image", "inspect", sandbox.image_id()], env=env,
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
    assert {r["id"] for r in result["value"]["items"]} == REVIEWED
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
    assert set(member_script._reviewed()) == REVIEWED - {"압축", "이베이리서치행"}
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


def test_image_pin_and_recipe_are_checked(tmp_path, monkeypatch):
    import hashlib
    from pathlib import Path
    folder = Path(__file__).resolve().parents[1] / "scripts/member_python"
    recipe = [folder / "Dockerfile", folder / "requirements.lock"]
    assert hashlib.sha256(b"\0".join(p.read_bytes().replace(b"\r\n", b"\n")
                                     for p in recipe)).hexdigest() == sandbox.IMAGE_RECIPE
    pin = tmp_path / "pin.json"
    monkeypatch.setattr(sandbox, "image_pin", lambda: pin)
    for bad in (None, {}, {"recipe": "stale", "image": "sha256:" + "0"*64},
                {"recipe": sandbox.IMAGE_RECIPE, "image": "latest"}):
        if bad is not None:
            pin.write_text(json.dumps(bad))
        with pytest.raises(sandbox.SandboxError):
            sandbox.image_id()


def test_reviewed_limits_deny_unsupported_operations(talk, monkeypatch):
    _, _, _, ibl = talk
    monkeypatch.setattr(sandbox, "run", lambda *a: pytest.fail("호출 전 인자 제한 누락"))
    for name, args in (("잔여추정", {"mode": "sample"}), ("야후옥션낙찰", {"검색어": "X"}),
                       ("일감표본조회", {"_files": ["wrong-path.json"]}), ("일감표본조회", {"source": ".*"}),
                       ("폴더용량", {}), ("이미지변환", {"path": "f.png", "strip_exif": False}),
                       ("보고서HTML", {"src": "a", "_files": ["a"], "dst": "out/a.html", "publish": "review"}),
                       ("보고서HTML", {"src": "a", "_files": ["a"], "dst": "../a.html"})):
        assert not ibl('[self:script]{id:$name,args:$args}', name=name, args=args)["success"]


@pytest.mark.system
def test_reviewed_offline_inputs(engine, talk, tmp_path):
    _, _, _, ibl = talk

    def run(name, **args):
        result = ibl('[self:script]{id:$name,args:$args}', name=name, args=args)
        assert result["success"], result
        return result["value"]

    root = home.files_root("alice", tmp_path)

    def put(path, data):
        assert home._write_bytes(root, path, data.encode())["success"]
        return path

    rates = put("자료/장터/가게.md", "```yaml\n판매_수수료율: 0.1\n```")
    result = run("한달장사", _files=[rates], 지식="자료", 파는곳="가게", 판값=10000, 매입=6000, 월주문수=10)
    assert result["items"][0]["월_순이익"] == 30000
    assert run("잔여추정", relevant=2, sampled=10, unseen=100)["missed_estimate"] == 20
    assert run("코드조사범위", op="prepare", targets=[{"name": "x", "pattern": "abc"}])["targets"][0]["name"] == "x"
    sample = put("outputs/money_reports/samples/g2b/2026-12-14.json", '[{"title":"job","price":123}]')
    assert run("일감표본조회", _files=[sample])["items"][0]["price_number"] == 123
    assert run("폴더용량", _files=[rates])["items"] == [
        {"title": "자료", "mb": 0, "bytes": (root / rates).stat().st_size}]
    listing = {"items": [{"title": "A", "price": 900}, {"title": "B", "price": 1100}]}
    for k in ("listing", "items", "search", "initialState", "pageProps", "props"):
        listing = {k: listing}
    page = put("page.html", '<script id="__NEXT_DATA__">' + json.dumps(listing) + "</script>")
    assert run("야후옥션낙찰", _files=[page], 저장된_페이지=page, 포함="A|B")["고른_것"]["중앙값"] == 1000
    ref = dict(project_ref="p", thread_ref="t", question_id="q", revision=1, revision_digest="d")
    row = dict(**ref, origin="test", text="질문", status="open", scope="한정", provisional_answer="판단",
               supporting=[], contradicting=[], gaps=[], next_probes=[])
    assert "판단" in run("연구판단보기", selection={"selected": ref, "history": [row]})["text"]
    md = put("doc.md", '# 표\n\n|A|B|\n|---|---|\n|1|2|\n\n<script>alert(1)</script>\n<img src="https://bad.invalid/">')
    result = run("보고서HTML", _files=[md], src=md, dst="out/doc.html")
    html = (root / result["saved_files"][0]["path"]).read_text(encoding="utf-8")
    assert "<table>" in html and "<script" not in html and "bad.invalid" not in html


@pytest.mark.system
def test_office_files_round_trip_in_fresh_containers(engine, talk, tmp_path):
    _, _, _, ibl = talk

    def python(code, paths):
        result = ibl('[self:write]{path:"task.py",content:$src}; [self:script]{path:"task.py",args:$a}',
                     src=code, a={"_files": paths, "paths": paths})
        assert result["success"], result
        return result["value"]

    upload = home.save_upload("alice", "orders.csv", "지역,액수\n서울,12\n부산,4\n서울,-2\n".encode(), tmp_path)
    value = python("""
import json, os, sys
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from PIL import Image
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
region = pd.read_csv(json.load(sys.stdin)["paths"][0]).groupby("지역")["액수"].sum()
total = int(np.sum(region.values))
region.to_excel("out/summary.xlsx", engine="xlsxwriter")
font = os.environ["KOREAN_FONT"]
plt.bar(region.index, region.values)
plt.xticks(fontproperties=FontProperties(fname=font))
plt.savefig("out/chart.png")
photo = Image.new("RGB", (120, 80), "blue")
exif = Image.Exif()
exif[315] = "private"
photo.save("out/photo.jpg", exif=exif)
pdfmetrics.registerFont(TTFont("Korean", font))
pdf = Canvas("out/summary.pdf")
pdf.setFont("Korean", 12)
pdf.drawString(30, 730, f"총액 {total}")
pdf.save()
print(json.dumps({"total": total}))
""", [upload["path"]])
    assert value["total"] == 14
    files = [row["path"] for row in value["saved_files"]]
    jpg = next(f for f in files if f.endswith(".jpg"))
    converted = ibl('[self:script]{id:"이미지변환",args:$a}',
                    a={"_files": [jpg], "path": jpg, "width": 60, "format": "webp"})
    assert converted["success"], converted
    files.append(converted["value"]["saved_files"][0]["path"])
    assert python("""
import json, sys, openpyxl, pdfplumber
from PIL import Image
from pathlib import Path
from pypdf import PdfReader
files = {Path(f).suffix:f for f in json.load(sys.stdin)["paths"]}
assert list(openpyxl.load_workbook(files[".xlsx"]).active.values)[1:] == [("부산",4),("서울",10)]
assert "총액 14" in PdfReader(files[".pdf"]).pages[0].extract_text()
with pdfplumber.open(files[".pdf"]) as pdf:
    assert "총액" in pdf.pages[0].extract_text()
assert Image.open(files[".jpg"]).getexif()[315] == "private"
image = Image.open(files[".webp"])
assert image.size == (60,40) and not image.getexif()
Image.open(files[".png"]).verify()
print(14)
""", files) == 14
    for name in files:
        with pytest.raises(ValueError):
            home.file_path("bob", name, tmp_path)
