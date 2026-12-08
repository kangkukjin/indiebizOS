"""Phone execution preserves rehearsal provenance without activating hardware."""
import importlib.util
from pathlib import Path

import boot_paths  # noqa: F401
import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
import system_tools
from thread_context import get_task_origin, get_current_surface


@pytest.fixture
def phone_routes(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "phone-companion/app/src/main/python/phone_execution_routes.py"
    spec = importlib.util.spec_from_file_location("phone_routes_origin_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = FastAPI()
    module.install(app, lambda: str(tmp_path), lambda value: value)
    return app


@pytest.mark.parametrize("origin", ["training", "test"])
def test_execution_sets_and_restores_isolated_origin(phone_routes, monkeypatch, origin):
    seen = []
    def execute(request, project_path, agent_id):
        seen.append((get_task_origin(), get_current_surface(), agent_id))
        return {"success": True, "value": 3}
    monkeypatch.setattr(system_tools, "_execute_ibl_unified", execute)
    with TestClient(phone_routes) as client:
        assert client.post("/ibl/execute", json={"code": "return 3", "origin": origin, "surface": "web", "agent_id": "limb"}).json()["success"]
        assert client.post("/ibl/execute", json={"code": "return 3"}).json()["success"]
    assert seen == [(origin, "web", "limb"), (None, None, "phone")]


def test_execution_restores_origin_after_exception(phone_routes, monkeypatch):
    seen = []
    def execute(request, project_path, agent_id):
        seen.append(get_task_origin())
        if len(seen) == 1:
            raise RuntimeError("test failure")
        return {"success": True}
    monkeypatch.setattr(system_tools, "_execute_ibl_unified", execute)
    with TestClient(phone_routes, raise_server_exceptions=False) as client:
        assert client.post("/ibl/execute", json={"code": "return 3", "origin": "training"}).status_code == 500
        assert client.post("/ibl/execute", json={"code": "return 3"}).status_code == 200
    assert seen == ["training", None]


@pytest.mark.parametrize("origin", ["user", {}, ["training"]])
def test_untrusted_metadata_does_not_grant_user_origin(phone_routes, monkeypatch, origin):
    seen = []
    def execute(request, project_path, agent_id):
        seen.append(get_task_origin())
        return {"success": True}
    monkeypatch.setattr(system_tools, "_execute_ibl_unified", execute)
    assert TestClient(phone_routes).post("/ibl/execute", json={"code": "return 3", "origin": origin}).status_code == 200
    assert seen == [None]


def test_phone_forwards_shipped_newspaper_buttons_to_hub(tmp_path, monkeypatch):
    import runtime_utils
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: root)
    source = root / "phone-companion/app/src/main/python/phone_execution_routes.py"
    spec = importlib.util.spec_from_file_location("phone_newspaper_route", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sent = []

    async def hub(path, payload):
        sent.append((path, payload))
        return httpx.Response(200, json={"success": True, "value": "허브 응답"})

    app = FastAPI()
    module.install(app, lambda: str(tmp_path), lambda value: value, mac_post_json=hub)
    buttons = yaml.safe_load((root / "data/instruments/newspaper.yaml").read_text())["modes"][-1]["buttons"]
    monkeypatch.setattr(system_tools, "_execute_ibl_unified", lambda *a, **kw: {"value": "폰 실행"})
    with TestClient(app) as client:
        for button in buttons:
            body = {"code": button["action"], "edition": 2, "surface": "web", "project_id": "앱모드",
                    "inputs": {}, "declared_inputs": [], "project_path": ".", "origin": "test"}
            assert client.post("/ibl/execute", json=body).json()["value"] == "허브 응답"
            path, payload = sent[-1]
            assert path == "/ibl/execute" and payload["code"] == button["action"]
            assert payload["project_id"] == "앱모드" and payload["origin"] == "test"
            assert client.post("/ibl/execute", json={**body, "check": True}).json()["success"]
            assert sent[-1][1]["check"] is True
            assert client.post("/ibl/execute", json={**body, "inputs": {"id": "다른작업"}}).status_code == 400
        assert client.post("/ibl/execute", json={**body, "code": "return 1"}).json()["value"] == "폰 실행"
    assert len(sent) == 2 * len(buttons)


def test_registered_app_scripts_share_and_receive_clipboard(phone_routes, monkeypatch):
    """실제 버튼 인수·APK 모듈 배치·폰 HTTP 경로를 연결하고 Android 효과만 대역으로 둔다."""
    import json
    import sys
    from types import SimpleNamespace
    import runtime_utils

    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "phone-companion/app/src/main/python"))
    import indiebiz_app_scripts as scripts
    monkeypatch.setattr(scripts, "__path__", [str(root / "data/scripts")])
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: root)
    effects = []

    def share(data, filename, mime):
        effects.append(("share", data, filename, mime))
        return "Download/" + filename

    native = SimpleNamespace(shareFile=share,
                             setClipboard=lambda text: effects.append(("copy", text)) is None,
                             notify=lambda *args: effects.append(("notify", *args)) is None)
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=lambda name: native))
    client = TestClient(phone_routes)
    for app, name, mime in (("newspaper", "newspaper.html", "text/html"), ("report", "report.md", "text/markdown")):
        mode = yaml.safe_load((root / f"data/instruments/{app}.yaml").read_text())["modes"][0]
        button = mode["buttons"][0]
        assert button["phone_only"] and f'filename: "{name}"' in button["action"]
        response = client.post("/launcher/phone-app-script/" + button["phone_script"],
                               json={"content": "한글 문서", "filename": name, "mime": mime})
        assert response.json()["location"] == "Download/" + name
        assert effects[-1] == ("share", "한글 문서".encode(), name, mime)

    command = {"phone_app_script": "폰클립보드전달", "args": {"text": '줄1\n"줄2"'}}
    path, args = scripts.pushed_request(json.dumps(command))
    assert client.post(path, json=args).json() == {"success": True, "copied": True, "notified": True}
    assert effects[-2] == ("copy", args["text"]) and effects[-1][0] == "notify"
    native.setClipboard = lambda text: False
    assert client.post(path, json=args).json()["copied"] is False
    assert len(effects) == 4
    assert scripts.pushed_request("return 1", "owner") == ("/ibl/execute", {"code": "return 1", "agent_id": "owner"})
    assert client.post("/launcher/phone-app-script/다른스크립트", json={}).status_code == 400
    assert client.post("/launcher/phone-app-script/폰파일공유", json={"filename": "../bad", "content": "x", "mime": "text/plain"}).status_code == 400


def test_launcher_clipboard_uses_one_job_for_selected_updated_phone(monkeypatch):
    import asyncio
    import json
    import api_launcher_web as launcher
    import device_registry
    import phone_jobs

    sent = []
    target = {"device_id": "chosen-phone", "url": "http://phone.test", "capabilities": ["phone-app-scripts-v1"]}
    monkeypatch.setattr(device_registry, "live_with_capability", lambda cap: [target])
    monkeypatch.setattr(phone_jobs, "enqueue", lambda device, command: sent.append((device, json.loads(command))) or "job1")
    monkeypatch.setattr(phone_jobs, "wait_result", lambda job, timeout: None)
    assert asyncio.run(launcher.clip_to_phone(launcher.ClipToPhone(text="복사"))) == {
        "success": True, "queued": True, "job_id": "job1"}
    assert sent == [("chosen-phone", {"phone_app_script": "폰클립보드전달", "args": {"text": "복사"}})]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *(__import__("sys").argv[1:])]))
