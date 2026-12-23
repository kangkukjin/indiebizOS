"""다섯 독립 앱의 실제 호출 경계. 원장은 임시 경로, 네트워크는 대역으로 검사한다."""
import json
from pathlib import Path
import re
from types import SimpleNamespace

import boot_paths  # noqa: F401
from common.pkg_utils import load_sibling, load_singleton
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
TOOLS = DATA / "packages/installed/tools"
OPS = TOOLS / "system_essentials/script_ops.py"
REGISTRY = yaml.safe_load((DATA / "scripts/registry.yaml").read_text())
APP_IDS = {"music": "음악보관함", "contest": "공모전검색", "portal": "포털관리",
           "bulletin": "게시판관리", "showcase": "공개파일관리"}


def app(name):
    return yaml.safe_load((DATA / f"instruments/{name}.yaml").read_text())


def actions(value):
    if isinstance(value, str) and value.startswith("["):
        yield value
    if isinstance(value, dict):
        for v in value.values():
            yield from actions(v)
    if isinstance(value, list):
        for v in value:
            yield from actions(v)


@pytest.fixture
def apps(monkeypatch):
    import runtime_utils
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: ROOT)
    runtime = load_singleton(str(OPS), "app_runtime", module_key="indiebiz_app_runtime")
    # app_runtime 은 get_base_path 를 불러올 때의 이름으로 잡아 둔다. 같은 워커의 앞 시험이 임시 몸을 세운 채
    # 이 모듈을 처음 불러오면 그 임시 폴더가 박힌다(test_capability_changes 뒤에서 간헐 실패, 2026-12-23).
    monkeypatch.setattr(runtime, "get_base_path", lambda: ROOT)
    monkeypatch.setattr(runtime, "_modules", {})
    return runtime


def test_every_screen_and_idiom_binds_only_registered_inputs(apps, tmp_path, monkeypatch):
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime

    registry = load_registry(str(tmp_path))
    catalog = yaml.safe_load((DATA / "ibl_nodes.yaml").read_text())["nodes"]
    seen = []
    for name, sid in APP_IDS.items():
        assert all(name not in node["actions"] for node in catalog.values())
        module = apps._implementation(sid, REGISTRY[sid])
        if name != "contest":
            assert set(module._OPERATIONS) == set(REGISTRY[sid]["callable_contract"]["enums"]["op"])
        assert app(name)["instrument"] == name
        assert app(name)["edition"] == 2

    def stub(sid, entry):
        def invoke(args):
            seen.append((sid, args))
            return {"items": [], "count": 0}
        return SimpleNamespace(run=invoke)

    monkeypatch.setattr(apps, "_implementation", stub)
    for name, sid in APP_IDS.items():
        for code in actions(app(name)):
            assert code.startswith("[self:script]")
            inputs = {k: "1" for k in re.findall(r"\$(\w+)", code)}
            if "item" in inputs:
                item = {k: "1" for k in re.findall(r"\$item\.(\w+)", code)}
                item.update(folder={"path": "1"}, board={"id": "1"}, basket={"id": "1"})
                inputs["item"] = item
            plan = compile_program(code, registry, inputs=inputs)
            assert not plan.issues, (code, plan.report())
            result = Runtime(plan, inputs=inputs).run()
            assert result["success"], (code, result)
            assert seen[-1][0] == ("포털관리" if name == "bulletin" and "포털관리" in code else sid)
    assert len(seen) == 62
    installed = json.loads((DATA / "idioms/installed.json").read_text())
    for fn in ("내음악찾기", "캐글대회찾기", "공개폴더목록", "게시판목록", "포털목록"):
        source = (DATA / "idioms" / installed[fn]).read_text()
        plan = compile_program(f"[fn:{fn}]", registry, definitions={fn: source})
        assert not plan.issues, plan.report()
        assert Runtime(plan).run()["success"]


def test_portal_and_member_only_open_the_fixed_query(apps, monkeypatch, tmp_path):
    import principal
    import vocabulary_state
    import thread_context
    from ibl_v2_entry import handle_request

    core = load_sibling(str(TOOLS / "community-portal/portal_core.py"), "portal_core")
    inst = {"id": "contest", **app("contest")}
    monkeypatch.setattr(core, "_derive_all_instruments", lambda: [inst])
    monkeypatch.setattr(core, "_ROOT", tmp_path)
    assert "contest" in {x["key"] for x in core.listable_universe({})}
    templates = core.collect_templates(inst)
    code, = templates
    assert core.template_allowed(code, {"q": "AI"}, ["q", "sort"], templates)[0]
    assert not core.template_allowed(code, {"id": "포털관리"}, [], templates)[0]
    assert not core.template_allowed(code.replace("공모전검색", "포털관리"), {}, [], templates)[0]

    sid = "공모전검색"
    mod = apps._implementation(sid, REGISTRY[sid])
    monkeypatch.setattr(mod, "check_api_key", lambda key: (True, ""))
    monkeypatch.setattr(mod, "api_call", lambda *a, **kw: [{"title": "test"}])
    monkeypatch.setattr(vocabulary_state, "is_active", lambda *a, **kw: True)
    query = {"id": sid, "args": {"keyword": "AI", "count": 1}}
    assert apps.member_query(query)["value"]["count"] == 1
    assert not apps.member_query({**query, "args_file": "/private"})["success"]
    assert apps.member_query({"id": "포털관리"}) is None
    with principal.narrow(principal.ANONYMOUS, "portal/tool"), thread_context.actor_context(origin="portal"):
        out = handle_request({"edition": 2, "code": code, "inputs": {"q": "AI"},
                              "declared_inputs": ["q", "sort"]}, str(tmp_path))
        assert out.get("success") and out["value"]["items"][0]["title"] == "test", out
        assert not apps.invoke("포털관리", REGISTRY["포털관리"], {})["success"]
    monkeypatch.setattr(vocabulary_state, "is_active", lambda *a, **kw: False)
    assert not apps.member_query(query)["success"]
    assert not apps.invoke(sid, {**REGISTRY[sid], "file": "other.py"}, {})["success"]


def test_apps_share_public_cores_and_keep_urls(apps, monkeypatch, tmp_path):
    import api_music
    import api_bulletin
    import portal_base

    def script(name):
        sid = APP_IDS[name]
        return apps._implementation(sid, REGISTRY[sid])

    def run(name, op, **params):
        sid = APP_IDS[name]
        result = apps.invoke(sid, REGISTRY[sid], dict(op=op, **params))
        assert result["success"], result
        return result["value"]

    for name, api in [("music", api_music), ("bulletin", api_bulletin), ("portal", portal_base)]:
        assert script(name)._core() is api._core()
    assert run("music", "stop")["stop_in_client"]
    data = tmp_path / "data"
    data.mkdir()
    sc = script("showcase")
    monkeypatch.setattr(sc, "_DATA_DIR", data)
    monkeypatch.setattr(sc, "_STATE_PATH", data / "showcase_state.json")
    run("showcase", "config", public_base="https://example.invalid")
    folder = run("showcase", "add", path=str(tmp_path))["items"][0]
    basket = run("showcase", "basket_save", title="test")["items"][0]
    run("showcase", "basket_toggle", basket_id=basket["id"], folder_id=folder["id"])
    assert "/s/" in run("showcase", "basket_list")["items"][0]["url"]

    bc = api_bulletin._core()
    pc = portal_base._core()
    for module in (bc, pc):
        monkeypatch.setattr(module, "_ROOT", tmp_path)
        for attr in ("_DATA", "_STATE_PATH", "_LOCK_PATH", "_AUDIT_PATH"):
            if hasattr(module, attr):
                path = getattr(module, attr)
                monkeypatch.setattr(module, attr, data / path.relative_to(DATA))
    monkeypatch.setattr(pc, "_derive_all_instruments", lambda: [])
    monkeypatch.setattr(pc, "list_members", lambda: [])
    monkeypatch.setattr(script("bulletin"), "get_base_path", lambda: tmp_path)
    board = run("bulletin", "create", title="test")["items"][0]
    assert "/b/" in board["url"]
    assert "/h/" in run("portal", "create", title="test")["url"]
    row = run("bulletin", "portals", board_id=board["id"])["items"][0]
    run("portal", "display", portal=row["portal_slug"], key=row["board_key"],
        enabled=row["enabled_next"], min_level=row["min_level_next"])
    assert run("bulletin", "portals", board_id=board["id"])["items"][0]["attached"]


def test_phone_portal_only_relays_fixed_local_forms(monkeypatch, tmp_path):
    import importlib.util
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import runtime_utils
    import system_tools

    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: ROOT)
    path = ROOT / "phone-companion/app/src/main/python/phone_execution_routes.py"
    spec = importlib.util.spec_from_file_location("_test_portal_phone", path)
    routes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(routes)
    sent = []

    async def hub(path, payload):
        sent.append(payload)
        return httpx.Response(200, json={"value": "hub"})

    web = FastAPI()
    routes.install(web, lambda: str(tmp_path), lambda value: value, mac_post_json=hub)
    monkeypatch.setattr(system_tools, "_execute_ibl_unified", lambda *a, **kw: {"value": "local"})
    templates = set(actions(app("portal")))
    assert set(routes._portal_templates()) == templates
    with TestClient(web, client=("127.0.0.1", 12345)) as client:
        for code in templates:
            names = list(routes._portal_templates()[code])
            inputs = {k: {"id": "n1"} if k == "item" else "test" for k in names}
            body = {"code": code, "inputs": inputs, "declared_inputs": names,
                    "edition": 2, "project_id": "앱모드", "project_path": ".", "surface": "web"}
            assert client.post("/ibl/execute", json=body).json()["value"] == "hub"
            assert "project_path" not in sent[-1] and sent[-1]["inputs"] == inputs
        for extra in ({"inputs": {"id": "unexpected"}}, {"function_refs": []}, {"agent_id": "owner"}):
            assert client.post("/ibl/execute", json={**body, **extra}).status_code == 400
        other = code.replace("포털관리", "게시판관리")
        assert client.post("/ibl/execute", json={**body, "code": other}).json()["value"] == "local"
    with TestClient(web) as client:
        assert client.post("/ibl/execute", json=body).status_code == 403
    assert len(sent) == len(templates)
