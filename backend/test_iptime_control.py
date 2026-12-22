"""실제 키체인·공유기 없이 전체 IBL 경로와 승인 경계를 검사한다."""
import json
import sys
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

import boot_paths  # noqa: F401
import hardware_registry as hardware
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "data/scripts"))
try:
    import iptime_control as h
    import iptime_setup as setup
    import iptime_monitor as monitor
finally:
    sys.path.pop(0)


@pytest.fixture(scope="module")
def registry():
    return load_registry(str(ROOT))


@pytest.fixture
def device(monkeypatch, tmp_path):
    import script_process
    monkeypatch.setattr(hardware, "_store_path", lambda: tmp_path / "hardware.json")
    monkeypatch.setattr(h.history, "folder", lambda: tmp_path / "history")
    hardware.register("공유기", {"ip": "192.168.0.1"}, driver="iptime")

    def run(argv, payload, **kwargs):
        assert Path(argv[-1]).name == "iptime_control.py"
        return dict(exit_code=0, stdout=json.dumps(h.execute(json.loads(payload))),
                    stderr="", timed_out=False)

    monkeypatch.setattr(script_process, "run_process", run)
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
    result = h.execute(args)
    assert not result["success"] and not device.calls and "PRIVATE" not in str(result)


def test_read_only(device):
    assert h.execute({})["items"][0]["model"] == "A604G-MU"
    assert h.execute({"op": "devices"})["items"][0]["name"] == "mac"
    assert h.execute({"op": "leases"})["items"][0]["ip"] == "192.168.0.3"
    assert h.execute({"op": "forwards"})["items"] == []
    wifi = h.execute({"op": "wifi"})
    assert wifi["items"][0]["ssid"] == "home" and "PRIVATE" not in str(wifi)
    assert not device.approvals and device.calls[-1] == ("session/logout", None)
    device.responses["wireless/bss/show"] = {"unsupported": []}
    assert not h.execute({"op": "wifi"})["success"]


def test_captcha_never_retried(device):
    device.responses["session/login"] = b'{"error":{"code":-31997,"data":"PRIVATE"}}'
    result = h.execute({})
    assert "보안문자" in result["error"] and "PRIVATE" not in str(result)
    assert len(device.calls) == 1


@pytest.mark.parametrize("supported", [False, None, {"has": False}, "unknown"])
def test_unknown_support_blocks_write(device, supported):
    device.responses["api/has"] = supported
    assert not h.execute({"op": "reboot"})["success"]
    assert not device.approvals and ("reboot/now", None) not in device.calls


def test_settings_verified_and_idempotent(device):
    assert h.execute({"op": "rename", "name": "office"})["verified"]
    assert h.execute({"op": "set_led", "enabled": False})["verified"]
    assert device.responses["led/config"] == {"active": 0}
    assert not h.execute({"op": "set_led", "enabled": False})["changed"]
    assert len(device.approvals) == 2
    device.responses["led/config"] = {"active": 1, "schedule": "night"}
    assert not h.execute({"op": "set_led", "enabled": False})["success"]
    assert len(device.approvals) == 2


def test_no_write_after_change_during_approval(device, monkeypatch):
    def changed(*args):
        device.responses["system/name"] = "other"
    monkeypatch.setattr(h.local, "approve", changed)
    assert not h.execute({"op": "rename", "name": "new"})["success"]
    assert ("system/name", "new") not in device.calls


def test_no_write_on_cancel(device, monkeypatch):
    def cancel(*args):
        raise h.RouterError("취소")
    monkeypatch.setattr(h.local, "approve", cancel)
    assert not h.execute({"op": "reboot"})["success"]
    assert ("reboot/now", None) not in device.calls


def test_unknown_effect_no_retry(device):
    device.responses["reboot/now"] = TimeoutError("PRIVATE")
    result = h.execute({"op": "reboot"})
    assert result["effect_unknown"] and not result["success"] and "PRIVATE" not in str(result)
    assert device.calls.count(("reboot/now", None)) == 1


def test_accepted_not_completed(device):
    result = h.execute({"op": "reboot"})
    assert result["accepted"] and not result["verified"]
    assert len(device.approvals) == 1


def test_unverified_change(device):
    device.responses["system/name"] = lambda data: "before" if data is None else True
    result = h.execute({"op": "rename", "name": "after"})
    assert not result["success"] and result["effect_unknown"]


@pytest.mark.parametrize("code", ['{op:"rename"}', '{op:"set_led"}', '{op:"wifi",name:"x"}',
                                  '{op:"status",password:"PRIVATE"}', '{op:"invalid"}'])
def test_reject_invalid_ibl(code, registry):
    plan = compile_program('[self:script]{id:"공유기제어",args:' + code + '}', registry)
    assert plan.report()["status"] == "invalid"


def test_app_actions_run_through_ibl(device, registry):
    cfg = yaml.safe_load((ROOT / "data/instruments/iptime.yaml").read_text())
    for mode in cfg["modes"]:
        plan = compile_program(mode["action"], registry)
        assert plan.report()["status"] != "invalid", plan.report()
        result = Runtime(plan).run()
        assert result["success"] and "PRIVATE" not in str(result), result
    assert len([c for c in device.calls if c[0] == "session/logout"]) == 4


def test_method_support_is_not_write_validation(device):
    device.responses["api/has"] = lambda method: {"result": method == "system/name"}
    result = h.execute({"op": "capabilities"})
    rows = {row["op"]: row for row in result["items"]}
    assert rows["rename"] == {"op": "rename", "method_supported": True, "change": True}
    assert not rows["reboot"]["method_supported"] and not device.approvals
    assert all(method in ("session/login", "session/logout", "api/has") for method, _ in device.calls)


@pytest.mark.parametrize("failed", [False, True])
def test_setup_saves_only_after_valid_session(device, monkeypatch, failed, capsys):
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
    plan = compile_program('[self:script]{id:"공유기제어",args:{op:"set_led",enabled:false}}', registry)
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
        return h.execute({"op": op})["items"]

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
    assert h.execute({"op": "set_led", "enabled": False})["verified"]
    assert device.responses["led/config"] == {"mode": "off"}


GATEWAY = "02:00:00:00:00:01"
FIRST = "02:00:00:00:00:10"
SECOND = "02:00:00:00:00:20"
STATIONS = "network/interface/lan/stations"


def station(mac=FIRST, ip="192.168.0.8", down=100, up=50, duration=60):
    return {"mac": mac, "info": {"ip": ip, "name": "TV", "key": "PRIVATE"},
            "connection": {"type": "wireless", "wireless": {
                "bss": "2g.1", "down_bytes": down, "up_bytes": up, "duration": duration}}}


@pytest.fixture
def watch(device, monkeypatch, tmp_path):
    device.now = 1700000000
    device.responses[STATIONS] = [station()]
    device.responses["product/info"] = {"mac": GATEWAY}
    monkeypatch.setattr(h.history, "time", SimpleNamespace(time=lambda: device.now))
    monkeypatch.setattr(h.history, "model", lambda addr: "model")
    h.history.folder().mkdir(parents=True)
    (h.history.folder() / "monitor.json").write_text(json.dumps({
        "address": "http://192.168.0.1", "model": "model", "mac": GATEWAY}))

    def collect(gateway=GATEWAY, step=300):
        device.now += step
        return h.execute({"op": "record", "gateway": gateway})

    device.collect = collect
    return device


def events(**args):
    return [r["event"] for r in h.execute(dict(op="history", **args))["items"]]


def test_observation_identity_counters_and_offline_lookup(watch):
    assert watch.collect(gateway="2:0:0:0:0:1")["devices"] == 1
    assert watch.collect(step=15)["recorded"] is False
    assert events() == ["baseline"]
    assert h.execute({"op": "usage"})["items"][0]["down_bytes"] is None
    watch.responses[STATIONS] = [station(ip="192.168.0.9", down=450, up=90, duration=360), station(SECOND)]
    assert watch.collect()["devices"] == 2
    watch.responses[STATIONS] = [station(SECOND, down=60, up=10, duration=10)]
    watch.collect()
    watch.responses[STATIONS] = [station(down=2000), station(SECOND, down=85, up=17)]
    watch.collect()
    watch.calls.clear()
    assert events(query=FIRST) == ["return", "left", "changed", "baseline"]
    assert events(query=SECOND) == ["restart", "new"]
    data = h.execute({"op": "usage", "query": "tv"})
    assert [(r["down_bytes"], r["up_bytes"]) for r in data["items"]] == [(350, 40), (25, 7)]
    assert not watch.calls and "PRIVATE" not in str(data)
    assert b"PRIVATE" not in (h.history.folder() / "history.db").read_bytes()


def test_gap_failure_and_stale_gateway(watch):
    assert not watch.collect(gateway=SECOND)["success"] and not watch.calls
    assert events() == ["network"]
    watch.collect()
    watch.responses[STATIONS] = [{"unknown": "bad"}]
    assert not watch.collect()["success"]
    watch.responses[STATIONS] = []
    watch.collect()
    watch.responses[STATIONS] = [station(down=4000)]
    watch.collect(step=900)
    assert "left" not in events() and "return" not in events()
    assert {"failed", "resumed", "gap", "observed"}.issubset(events())
    assert h.execute({"op": "usage"})["items"][0]["down_bytes"] is None
    watch.collect(step=31 * 86400)
    assert events(days=30) == ["baseline"]


def test_collection_stops_after_rejection(watch):
    watch.responses["session/login"] = b'{"error":{"code":-31997}}'
    assert not watch.collect()["success"]
    assert not watch.collect()["success"]
    assert len(watch.calls) == 1 and events() == ["blocked"]


def test_history_ignores_other_models_before_login(watch, monkeypatch):
    monkeypatch.setattr(h.history, "model", lambda addr: "other")
    assert not watch.collect()["success"] and not watch.calls
    assert events() == ["network"]


@pytest.mark.parametrize("args", [{"days": 0}, {"days": True}, {"days": 31}, {"query": 3}, {"gateway": FIRST}])
def test_history_rejects_bad_parameters(watch, args):
    assert not h.execute(dict(op="history", **args))["success"]
    assert not watch.calls


def test_search_uses_normalized_name(watch):
    import unicodedata
    watch.responses[STATIONS][0]["info"]["name"] = unicodedata.normalize("NFD", "거실TV")
    watch.collect()
    assert events(query=" 거실tv ") == ["baseline"]


def test_product_code_preflight_is_anonymous(monkeypatch):
    requests = []

    class Page:
        status = 200

        def request(self, verb, path):
            requests.append((verb, path))

        def getresponse(self):
            return self

        def read(self, size):
            return b'    PRODUCT: "example-router"'

        def close(self):
            pass

    monkeypatch.setattr(h.history.http.client, "HTTPConnection", lambda *a, **kw: Page())
    assert h.history.model("http://192.168.0.1") == "example-router"
    assert requests == [("GET", "/ui/")]


def test_registration_is_checked_before_login_and_after_approval(device, monkeypatch):
    target = h.hardware.devices()[0]["device_id"]
    assert not h.execute({"target": "unknown"})["success"]
    h.hardware.register("다른 주소", {"ip": "192.168.0.2"}, driver="iptime", target=target)
    assert not h.execute({"target": target})["success"]
    assert not device.calls
    h.hardware.register("공유기", {"ip": "192.168.0.1"}, driver="iptime", target=target)
    monkeypatch.setattr(h.local, "approve", lambda *_: h.hardware.update(target, paused=True))
    assert not h.execute({"op": "rename", "name": "New"})["success"]
    assert device.responses["system/name"] == "home"
    assert not h.execute({"op": "record", "gateway": GATEWAY})["success"]
    h.hardware.update(target, remove=True)
    assert not h.execute({})["success"]


def test_presence_names_only_registered_addresses_and_admits_missing_past(watch, monkeypatch):
    watch.responses[STATIONS] = [station(), station(mac=SECOND, ip="192.168.0.9")]
    watch.collect(); watch.collect()
    monkeypatch.setattr(h, "_registered", lambda: {FIRST: {"device_id": "tv-1", "alias": "거실TV", "kind": "tv"}})
    data = h.execute({"op": "presence"})
    rows = {r["device"]: r for r in data["items"]}
    assert (rows["tv-1"]["kind"], rows["tv-1"]["label"]) == ("tv", "거실TV")
    assert rows[SECOND]["kind"] is None           # 이름이 같아도 등록된 기기로 넘겨짚지 않는다
    assert rows["tv-1"]["minutes"] == 10 and "truncations" not in data
    day = rows["tv-1"]["day"]
    assert h.execute({"op": "presence", "before": day})["items"] == []
    assert "truncations" not in h.execute({"op": "presence", "start": day})
    assert h.execute({"op": "presence", "start": "2000-01-01"})["truncations"][0]["scope"] == "selection"
    assert not h.execute({"op": "presence", "start": "어제"})["success"]
    assert not h.execute({"op": "presence", "days": 3})["success"]


def test_scheduled_payload_and_summary_use_the_same_script(watch, registry):
    job = monitor.job("192.168.0.1")
    assert job["StartInterval"] == 300
    payload = json.loads(GATEWAY.join(job["ProgramArguments"][-2:]))
    assert payload["edition"] == 2
    result = Runtime(compile_program(payload["code"], registry)).run()
    assert result["success"] and result["value"]["recorded"], result
    source = (ROOT / "data/idioms/iptime_summary.ibl").read_text()
    plan = compile_program('[fn:공유기접속요약]{기간:7}', registry,
                           definitions={"공유기접속요약": source})
    assert not plan.issues, plan.report()
    result = Runtime(plan).run()
    assert result["success"], result
    assert result["value"]["history"]["items"][0]["event"] == "baseline"
    assert result["value"]["usage"]["count"] == 1
