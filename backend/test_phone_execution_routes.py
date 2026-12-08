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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *(__import__("sys").argv[1:])]))
