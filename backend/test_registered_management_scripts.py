"""등록 스크립트와 앱·폰 경계. 개인 원장, 실제 USB 장치, 공개 서버를 사용하지 않는다."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
import yaml

import boot_paths  # noqa: F401
from common.platform_utils import IS_WINDOWS
from ibl_callable_contract import checked_values
from ibl_v2_types import guard

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "data/scripts"
REGISTRY = yaml.safe_load((SCRIPTS / "registry.yaml").read_text())


def call(base, name, **args):
    entry = REGISTRY[name]
    contract, params = checked_values(entry["callable_contract"], args)
    env = {**os.environ, "INDIEBIZ_BASE_PATH": str(base), "INDIEBIZ_CODE_ROOT": str(ROOT),
           "INDIEBIZOS_PROJECT_PATH": str(base / "work"),
           "PATH": str(base) + os.pathsep + os.environ["PATH"]}
    result = subprocess.run([sys.executable, str(SCRIPTS / entry["file"])],
                            input=json.dumps(params), text=True, env=env,
                            capture_output=True, timeout=30, check=True)
    value = json.loads(result.stdout)
    if value.get("success") is not False:
        guard(value, contract["result"], "등록 결과")
    return value


def test_index_and_notes_share_the_app_database(tmp_path):
    folder = tmp_path / "work/photos"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("one")
    disk = "디스크관리"
    assert call(tmp_path, disk, op="detail")["items"] == []
    assert call(tmp_path, disk, op="scan", path=".", volume_name="test")["file_count"] == 1
    assert call(tmp_path, disk)["items"][0]["name"] == "test"
    assert call(tmp_path, disk, op="summary", volume_name="test")["file_count"] == 1
    assert call(tmp_path, disk, op="set", path="photos", note="작업")["success"]
    assert call(tmp_path, disk, op="detail", root_path="photos")["items"][0]["note"] == "작업"
    assert (tmp_path / "data/packages/storage_scans/scans.json").is_file()


@pytest.mark.parametrize("accepted", [True, False])
def test_sync_usb_merge_and_cleanup(monkeypatch, accepted):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import phone_sync
    import business_sync
    import httpx
    calls = []

    def adb(argv, **kwargs):
        calls.append(argv[1:])
        return SimpleNamespace(returncode=0, stdout="List of devices attached\ntest\tdevice\n")

    def post(url, json, **kwargs):
        assert url.endswith("/business/sync/merge") and json == {"data": {"merged": True}}
        return SimpleNamespace(json=lambda: {"success": accepted, "stats": {"contact": {"updated": 1}}})

    def merge(bm, data):
        assert data == {"phone": True}
        bm["merged"] = True
        return {"contact": {"added": 1}}

    monkeypatch.setattr(subprocess, "run", adb)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"success": True, "data": {"phone": True}}))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(business_sync, "merge_business_db", merge)
    monkeypatch.setattr(business_sync, "export_business_db", lambda bm: bm)
    value = json.loads(phone_sync._phone_sync({}))
    assert value["success"] is accepted and value["from_phone"]["contact"]["added"] == 1
    assert calls[-1] == ["forward", "--remove", "tcp:8799"]


@pytest.mark.skipif(IS_WINDOWS, reason="격리된 adb 대역에 POSIX 실행 파일 사용")
def test_paper_build_outlives_call_and_only_publishes_on_request(tmp_path):
    from PIL import Image
    # 폰에 새 사진이 없고 웹 업로드 두 건이 대기 중인 경우.
    adb = tmp_path / "adb"
    adb.write_text("#!/bin/sh\nexit 0\n")
    adb.chmod(0o700)
    paper = "가족신문관리"
    uploads = tmp_path / "data/family_news/uploads"
    uploads.mkdir(parents=True)
    entries = [{"file": f"{n}.jpg", "name": "테스트", "used_in": None} for n in range(2)]
    for entry in entries:
        Image.new("RGB", (8, 8)).save(uploads / entry["file"])
    (uploads / "uploads.json").write_text(json.dumps(entries))
    assert call(tmp_path, paper, op="config", title="테스트", public_base="https://example.invalid",
                photo_limit="12")["settings"]["title"] == "테스트"
    value = call(tmp_path, paper, op="create", days="", photo_limit="")
    assert value["building"]
    eid = value["edition_id"]
    deadline = time.monotonic() + 20
    status = call(tmp_path, paper)
    while status["building"] and time.monotonic() < deadline:
        time.sleep(0.1)
        status = call(tmp_path, paper)
    assert status["drafts"][0]["id"] == eid and not status["published"], status
    assert call(tmp_path, paper, op="comments")["items"] == []
    assert len(call(tmp_path, paper, op="uploads")["items"]) == 2
    rows = call(tmp_path, paper, op="photos")["items"]
    assert len(rows) == 2
    assert call(tmp_path, paper, op="remove_photo", edition_id=eid, file=rows[0]["file"])["success"]
    assert call(tmp_path, paper, op="detail", edition_id=eid)["edition"]["photo_count"] == 1
    assert call(tmp_path, paper, op="publish", edition_id=eid)["public_url"].startswith("https://example.invalid/n/")
    assert call(tmp_path, paper)["published"][0]["id"] == eid
    assert not call(tmp_path, paper, op="delete", edition_id=eid)["success"]
    assert call(tmp_path, paper, op="delete", edition_id=eid, force=True)["success"]


def test_phone_local_scripts_are_separate_from_app_buttons(monkeypatch, tmp_path):
    import runtime_utils
    monkeypatch.syspath_prepend(str(ROOT / "phone-companion/app/src/main/python"))
    import indiebiz_app_scripts as phone
    monkeypatch.setattr(phone, "__path__", [str(SCRIPTS)])
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: ROOT)
    manifest = json.loads((ROOT / "data/phone_manifest.json").read_text())
    assert manifest["local_scripts"]["디스크관리"] == REGISTRY["디스크관리"]["file"]
    assert {"디스크용량분석", "폴더주석관리"} <= manifest["local_idioms"].keys()
    with pytest.raises(ValueError):
        phone.run("디스크관리", {})
    for params in [{"id": "폰동기화"}, {"id": "디스크관리", "op": "register"},
                   {"id": "디스크관리", "path": "test.py"}, {"id": "디스크관리", "args": {"op": "bad"}}]:
        with pytest.raises(ValueError):
            phone.run_ibl(params, str(tmp_path))


def test_app_actions_and_management_idioms_use_registered_contracts(monkeypatch, tmp_path):
    import script_process
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime

    registry = load_registry(str(tmp_path))
    calls = []

    def invoke(argv, payload, **kwargs):
        params = json.loads(payload or b"{}")
        op = params.get("op")
        calls.append((Path(argv[-1]).name, op, params))
        reply = {"items": [], "message": "ok", "success": True}
        if op == "status":
            reply.update(drafts=[], published=[], paper={}, settings={}, building={})
        if op == "create":
            reply.update(building=True, edition_id="t")
        if op == "publish":
            reply.update(public_url="https://example.invalid/n/ABCDE/")
        if not op:
            reply.update(from_phone={}, to_phone={})
        return {"exit_code": 0, "stdout": json.dumps(reply), "stderr": "", "timed_out": False}

    monkeypatch.setattr(script_process, "run_process", invoke)
    app = yaml.safe_load((ROOT / "data/instruments/family_news.yaml").read_text())
    assert app["instrument"] == "family_news" and not app["phone_render"]
    assert [mode["name"] for mode in app["modes"]] == ["신문", "제작", "편집", "방명록", "가족앨범", "설정"]
    for mode in app["modes"]:
        actions = [(mode["action"], {})]
        for view in mode["view"]:
            if "action" in view:
                actions.append((view["action"], {f["key"]: "" for f in view["fields"]}))
            if isinstance(view.get("button"), dict):
                actions.append((view["button"]["action"], {"item": {"file": "a.jpg", "edition_id": "t", "id": "t"}}))
        for code, inputs in actions:
            plan = compile_program(code, registry, inputs=inputs)
            assert not plan.issues, plan.report()
            result = Runtime(plan, inputs=inputs).run()
            assert result["success"], result
    assert all(file == "family_news.py" for file, _, _ in calls)
    assert [op for _, op, _ in calls] == ["status", "publish", "status", "create", "photos",
                                         "remove_photo", "comments", "uploads", "status", "config"]
    manifest = json.loads((ROOT / "data/idioms/installed.json").read_text())
    for name, args in [("디스크용량분석", '{경로:"."}'), ("폴더주석관리", '{경로:".",메모:"주석"}'),
                       ("폰주소록동기화", ""), ("가족신문초안만들기", "{기간:7,사진수:12}"),
                       ("가족신문발행", '{판:"t"}')]:
        definition = (ROOT / "data/idioms" / manifest[name]).read_text()
        plan = compile_program(f"[fn:{name}]" + args, registry, definitions={name: definition})
        assert not plan.issues, plan.report()
        result = Runtime(plan).run()
        assert result["success"], result
    assert [op for _, op, _ in calls[10:]] == ["scan", "summary", "set", "detail", None, "create", "publish"]
