"""실제 키체인·공유기 없이 전체 IBL 경로와 승인 경계를 검사한다."""
import json
import sys
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = next(p for p in PACKAGE.parents if (p / "backend/boot_paths.py").is_file())
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from common.pkg_utils import load_sibling
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

h = load_sibling(PACKAGE / "handler.py", "handler")
ctx = SimpleNamespace(tool_name="iptime_op")


@pytest.fixture(scope="module")
def registry(tmp_path_factory):
    from vocabulary_state import invalidate_inventory
    data = tmp_path_factory.mktemp("router-body") / "data"
    (data / "vocabulary").mkdir(parents=True)
    for name in ("ibl_nodes.yaml", "api_registry.yaml", "member_manifest.json",
                 "vocabulary_policy.yaml", "packages", "ibl_nodes_src"):
        (data / name).symlink_to(ROOT / "data" / name)
    (data / "vocabulary/activation.json").write_text(json.dumps(
        {"version": 1, "revision": 1, "active": {"iptime": True}}))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("INDIEBIZ_BASE_PATH", str(data.parent))
        patch.delenv("INDIEBIZ_CODE_ROOT", raising=False)
        invalidate_inventory()
        yield load_registry(str(data.parent))
    invalidate_inventory()


@pytest.fixture
def device(monkeypatch):
    state = SimpleNamespace(calls=[], approvals=[], responses={
        "system/info": {"model": "A604G-MU", "version": "16.x", "uptime": 200},
        "network/interface/lan/stations": {"stations": [{"ipaddr": "192.168.0.2", "hostname": "mac"}]},
        "dhcpd/lease/show": [{"ip": "192.168.0.3"}],
        "wireless/bss/show": [{"ssid": "home", "psk": "PRIVATE", "auth": {"value": "PRIVATE"}}],
        "portforward/get": {"rules": []}, "led/config": {"active": 1}, "system/name": "home",
        "api/has": True, "reboot/now": True, "session/login": True, "session/logout": True,
    })

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("192.168.0.1", None, 5)
            self.status = 200
            self.headers = Message()

        def request(self, verb, path, body, headers):
            assert (verb, path) == ("POST", "/cgi/service.cgi")
            assert headers["Origin"] == "http://192.168.0.1"
            obj = json.loads(body)
            method, params = obj["method"], obj.get("params")
            if method == "session/login":
                assert "Cookie" not in headers and params == {"id": "test", "pw": "PRIVATE"}
                self.headers.add_header("Set-Cookie", "efm_session_id=testsession; Path=/; HttpOnly")
            else:
                assert headers["Cookie"] == "efm_session_id=testsession"
            state.calls.append((method, params))
            value = state.responses[method]
            if callable(value):
                value = value(params)
            elif params is not None and method in ("system/name", "led/config"):
                state.responses[method] = params
                value = True
            if isinstance(value, Exception):
                raise value
            if isinstance(value, bytes):
                self.body = value
            else:
                self.body = json.dumps({"result": value}).encode()

        def getresponse(self):
            return self

        def read(self, limit):
            return self.body[:limit]

        def close(self):
            pass

    monkeypatch.setattr(h.local, "profile", lambda: dict(
        address="http://192.168.0.1", user="test", password="PRIVATE"))
    monkeypatch.setattr(h.local, "approve", lambda *args: state.approvals.append(args))
    monkeypatch.setattr(h.client.http.client, "HTTPConnection", Connection)
    return state


@pytest.mark.parametrize("address", [
    "https://example.com", "http://127.0.0.1", "http://8.8.8.8", "http://169.254.0.1",
    "http://user@192.168.0.1", "http://192.168.0.1/x", "ftp://10.0.0.1", "http://172.32.0.2",
])
def test_local_only(address):
    with pytest.raises(h.RouterError):
        h.local.origin(address)
    assert h.local.origin("https://172.16.0.1:9443/") == "https://172.16.0.1:9443"


@pytest.mark.parametrize("args", [
    {"op": "bad"}, {"op": "rename"}, {"op": "rename", "name": "test\n"},
    {"op": "set_led", "enabled": "false"}, {"op": "reboot", "enabled": True},
    {"op": "status", "password": "PRIVATE"}, {"address": "http://192.168.0.2"},
])
def test_invalid_before_login(args, device):
    result = h.execute(args, ctx)
    assert not result["success"] and not device.calls and "PRIVATE" not in str(result)


def test_read_only(device):
    assert h.execute({}, ctx)["items"][0]["model"] == "A604G-MU"
    assert h.execute({"op": "devices"}, ctx)["items"][0]["name"] == "mac"
    assert h.execute({"op": "leases"}, ctx)["items"][0]["ip"] == "192.168.0.3"
    assert h.execute({"op": "forwards"}, ctx)["items"] == []
    wifi = h.execute({"op": "wifi"}, ctx)
    assert wifi["items"][0]["ssid"] == "home" and "PRIVATE" not in str(wifi)
    assert not device.approvals and device.calls[-1] == ("session/logout", None)
    device.responses["wireless/bss/show"] = {"unsupported": []}
    assert not h.execute({"op": "wifi"}, ctx)["success"]


def test_captcha_never_retried(device):
    device.responses["session/login"] = b'{"error":{"code":-31997,"data":"PRIVATE"}}'
    result = h.execute({}, ctx)
    assert "보안문자" in result["error"] and "PRIVATE" not in str(result)
    assert len(device.calls) == 1


@pytest.mark.parametrize("supported", [False, None, {"has": False}, "unknown"])
def test_unknown_support_blocks_write(device, supported):
    device.responses["api/has"] = supported
    assert not h.execute({"op": "reboot"}, ctx)["success"]
    assert not device.approvals and ("reboot/now", None) not in device.calls


def test_settings_verified_and_idempotent(device):
    assert h.execute({"op": "rename", "name": "office"}, ctx)["verified"]
    assert h.execute({"op": "set_led", "enabled": False}, ctx)["verified"]
    assert device.responses["led/config"] == {"active": 0}
    assert not h.execute({"op": "set_led", "enabled": False}, ctx)["changed"]
    assert len(device.approvals) == 2
    device.responses["led/config"] = {"active": 1, "schedule": "night"}
    assert not h.execute({"op": "set_led", "enabled": False}, ctx)["success"]
    assert len(device.approvals) == 2


def test_no_write_after_change_during_approval(device, monkeypatch):
    def changed(*args):
        device.responses["system/name"] = "other"
    monkeypatch.setattr(h.local, "approve", changed)
    assert not h.execute({"op": "rename", "name": "new"}, ctx)["success"]
    assert ("system/name", "new") not in device.calls


def test_no_write_on_cancel(device, monkeypatch):
    def cancel(*args):
        raise h.RouterError("취소")
    monkeypatch.setattr(h.local, "approve", cancel)
    assert not h.execute({"op": "reboot"}, ctx)["success"]
    assert ("reboot/now", None) not in device.calls


def test_unknown_effect_no_retry(device):
    device.responses["reboot/now"] = TimeoutError("PRIVATE")
    result = h.execute({"op": "reboot"}, ctx)
    assert result["effect_unknown"] and not result["success"] and "PRIVATE" not in str(result)
    assert device.calls.count(("reboot/now", None)) == 1


def test_accepted_not_completed(device):
    result = h.execute({"op": "reboot"}, ctx)
    assert result["accepted"] and not result["verified"]
    assert len(device.approvals) == 1


def test_unverified_change(device):
    device.responses["system/name"] = lambda data: "before" if data is None else True
    result = h.execute({"op": "rename", "name": "after"}, ctx)
    assert not result["success"] and result["effect_unknown"]


@pytest.mark.parametrize("code", ['{op:"rename"}', '{op:"set_led"}', '{op:"wifi",name:"x"}',
                                  '{op:"status",password:"PRIVATE"}', '{op:"invalid"}'])
def test_reject_invalid_ibl(code, registry):
    plan = compile_program("[limbs:router]" + code, registry)
    assert plan.report()["status"] == "invalid"


def test_app_actions_run_through_ibl(device, registry):
    cfg = yaml.safe_load((PACKAGE / "ibl_actions.yaml").read_text())["actions"]["router"]
    for mode in cfg["app"]["modes"]:
        plan = compile_program(mode["action"], registry)
        assert plan.report()["status"] != "invalid", plan.report()
        result = Runtime(plan).run()
        assert result["success"] and "PRIVATE" not in str(result), result
    assert len([c for c in device.calls if c[0] == "session/logout"]) == 4


def test_method_support_is_not_write_validation(device):
    device.responses["api/has"] = lambda method: {"result": method == "system/name"}
    result = h.execute({"op": "capabilities"}, ctx)
    rows = {row["op"]: row for row in result["items"]}
    assert rows["rename"] == {"op": "rename", "method_supported": True, "change": True}
    assert not rows["reboot"]["method_supported"] and not device.approvals
    assert all(method in ("session/login", "session/logout", "api/has") for method, _ in device.calls)


@pytest.mark.parametrize("failed", [False, True])
def test_setup_saves_only_after_valid_session(device, monkeypatch, failed, capsys):
    setup = load_sibling(PACKAGE / "handler.py", "iptime_setup")
    answers = iter(["", "y", "test"])
    stored = []
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: "PRIVATE")
    monkeypatch.setattr(setup, "profile", lambda save: stored.append(save))
    if failed:
        device.responses["system/info"] = {}
        with pytest.raises(h.RouterError):
            setup.main()
        assert not stored
    else:
        setup.main()
        assert stored == [h.local.profile()]
    assert "PRIVATE" not in capsys.readouterr().out


def test_ibl_changes_require_confirmation(registry, device):
    plan = compile_program('[limbs:router]{op:"set_led",enabled:false}', registry)
    assert plan.report()["status"] != "invalid", plan.report()
    result = Runtime(plan).run()
    assert result["success"], result
    assert len(device.approvals) == 1 and device.responses["led/config"] == {"active": 0}


def test_env_priority_literal_and_refresh(monkeypatch, tmp_path):
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    monkeypatch.setenv("IPTIME_PASSWORD", "stale")
    monkeypatch.setattr(h.local, "_keychain", lambda _: pytest.fail("키체인을 읽으면 안 됨"))
    file = tmp_path / ".env"
    config = "IPTIME_URL=http://192.168.0.1/\nIPTIME_USERNAME=test\n"
    file.write_text(config + "IPTIME_PASSWORD='a#b${not_a_variable}'\n")
    assert h.local.profile() == {"address": "http://192.168.0.1", "user": "test",
                                 "password": "a#b${not_a_variable}"}
    file.write_text(config + "IPTIME_PASSWORD=updated\n")
    assert h.local.profile()["password"] == "updated"
    file.write_text(config)
    with pytest.raises(h.RouterError, match="IPTIME_PASSWORD"):
        h.local.profile()
    file.write_text(config.replace("192.168.0.1", "example.org") + "IPTIME_PASSWORD=PRIVATE")
    with pytest.raises(h.RouterError) as e:
        h.local.profile()
    assert "PRIVATE" not in str(e.value)


def test_absent_env_uses_keychain(tmp_path, monkeypatch):
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    monkeypatch.setattr(h.local, "_keychain", lambda _: "fallback")
    assert h.local.profile() == "fallback"
    (tmp_path / ".env").write_text("UNRELATED=1\n")
    assert h.local.profile() == "fallback"


def test_a604g_mu_read_shapes(device):
    device.responses.update({
        "system/info": {"version": "16.01.6", "uptime": 400},
        "product/info": {"name": "A604G-MU"},
        "network/interface/lan/stations": [{"mac": "test", "info": {"ip": "192.168.0.3",
            "name": "desktop"}, "connection": {"type": "wired"}}],
        "dhcpd/lease/show": [{"ip": "192.168.0.3", "desc": "desktop", "remaining": 600}],
        "portforward/get": {"user": [], "upnp": [{"name": "automatic"}]},
        "wireless/bss/show": [{"ssid": "wifi", "band": ["2g", "5g"], "password": "PRIVATE"}],
        "led/config": {"mode": "on"}, "system/name": "",
    })

    def read(op):
        return h.execute({"op": op}, ctx)["items"]

    assert read("status")[0]["model"] == "A604G-MU"
    actual = read("devices")[0]
    assert (actual["ip"], actual["name"], actual["interface"]) == ("192.168.0.3", "desktop", "wired")
    assert read("leases")[0]["name"] == "desktop"
    assert read("forwards") == []
    wifi = read("wifi")
    assert wifi[0]["band"] == "2g, 5g" and "PRIVATE" not in str(wifi)
    assert read("name") == [{"name": ""}]
    assert read("led") == [{"enabled": True}]
    assert not device.approvals
    assert h.execute({"op": "set_led", "enabled": False}, ctx)["verified"]
    assert device.responses["led/config"] == {"mode": "off"}
