"""Android OS driver: explicit target, correlated receipts, readback, no replay.

The same verifier runs beside the existing phone primitives and on the caller.
Only stdlib is loaded here; Android imports stay in the selected primitive.
"""
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sys
import uuid
from datetime import datetime, timezone

PROTOCOL = "android-control/1"
AUDIO = {"volume_status": "status", "volume": "set", "volume_step": "step",
         "volume_half": "half", "volume_mute": "mute", "volume_restore": "restore",
         "vibrate": "vibrate"}
REQUIRED = {
    "status": [], "volume_status": [], "volume": ["value"], "volume_step": ["value"],
    "volume_half": [], "volume_mute": [], "volume_restore": [], "vibrate": [],
    "brightness": ["value"], "brightness_auto": ["enabled"], "rotation": ["enabled"],
    "timeout": ["seconds"], "torch": ["enabled"], "sensor": ["sensor"],
    "screen_on": [], "screen_off": [], "settings_permission": [],
}
UI = {"ui_snapshot", "app_launch", "home", "back", "tap", "type_text"}
REQUIRED.update(ui_snapshot=[], app_launch=["package"], home=[], back=["snapshot_id"],
                tap=["snapshot_id"], type_text=["snapshot_id", "ref", "text"])
OPTIONAL = {a: ["stream"] for a in AUDIO}
OPTIONAL.update(vibrate=["stream", "duration_ms"], torch=["camera_id"], tap=["ref", "x", "y", "expect"], back=["expect"])
READS = {"status", "volume_status", "sensor", "ui_snapshot"}
REQUEST_ONLY = {"vibrate", "settings_permission"}
SENSORS = {"light", "proximity", "accelerometer", "gyroscope", "magnetic_field", "pressure"}


QUERY = {"ui_find", "ui_wait", "ui_read_list"}
REPLIES = {"reply_targets", "reply_prepare", "reply_status"}
SETTINGS = {"volume_status", "status", "volume", "brightness", "brightness_auto", "rotation", "timeout"}
UI.update(QUERY)
READS.update({"ui_find", "ui_wait", "reply_targets", "reply_status"})
REQUIRED.update(ui_find=["package", "selector"], ui_wait=["until"],
                ui_read_list=["package", "within"], sequence=["steps"],
                reply_targets=["package"], reply_prepare=["reply_ref", "text"],
                reply_status=["ticket"])
OPTIONAL.update(ui_snapshot=["view", "package"], ui_wait=["timeout_ms"],
                ui_read_list=["max_items", "max_scrolls", "coverage", "stop_on", "group"])


def extended(req):
    return req["action"] in QUERY | REPLIES | {"sequence"} or (
        req["action"] == "ui_snapshot" and ("view" in req or "package" in req))


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def steps(req):
    return req["steps"] if req["action"] == "sequence" else [req]


def plan_sources(req):
    names = {"phone_plan.py"}
    for step in steps(req):
        if step["action"] in SETTINGS:
            names.add("phone_control.py" if step["action"] in AUDIO else "phone_device.py")
    return sorted(names)


def features(req):
    flags = {"sequence"} if req["action"] == "sequence" else set()
    for step in steps(req):
        action = step["action"]
        if action in UI:
            flags.add("ui_query")
        if action == "ui_read_list":
            flags.add("ui_list")
        if action in REPLIES:
            flags.add("notification_reply")
    return flags


def _require(ok, message="잘못된 Android 계획 또는 선택 조건입니다."):
    if not ok:
        raise ValueError("INVALID_ARGUMENT: " + message)


def _package(pkg):
    _require(isinstance(pkg, str) and len(pkg) <= 255 and
             re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", pkg),
             "확인한 앱 패키지명을 지정하세요.")


def _selector(sel, nested=False):
    _require(isinstance(sel, dict) and set(sel) - {"within"})
    for k, v in sel.items():
        if k == "within" and not nested:
            _selector(v, True)
        elif k == "editable":
            _require(type(v) is bool)
        else:
            _require(k in {"label", "resource_id", "cls"} and isinstance(v, str) and 0 < len(v) <= 512)


def _predicate(pred, target=False):
    _require(isinstance(pred, dict) and set(pred) in (
        [{"package", "selector"}] if target else [{"package", "selector"}, {"package", "gone"}, {"package"}]))
    _package(pred["package"])
    for k in ("selector", "gone"):
        if k in pred:
            _selector(pred[k])


def _validate_plan(req):
    a = req["action"]
    if a == "sequence":
        parts = req["steps"]
        _require(isinstance(parts, list) and 1 <= len(parts) <= 8, "연속 제어는 1~8단계입니다.")
        checked, packages, families = [], set(), set()
        for i, part in enumerate(parts):
            _require(isinstance(part, dict) and isinstance(part.get("action"), str))
            op = part["action"]
            _require(op in SETTINGS | QUERY | {"ui_snapshot", "app_launch", "tap"})
            families.add("settings" if op in SETTINGS else "ui")
            if op == "tap":
                _require(set(part) == {"action", "target", "expect"})
                _predicate(part["target"], True)
                _predicate(part["expect"])
                _require(len(part["expect"]) == 2, "탭 후 확인할 요소를 지정하세요.")
                packages.update([part["target"]["package"], part["expect"]["package"]])
                checked.append(part)
                continue
            _require(op != "app_launch" or i == 0)
            if op == "ui_snapshot":
                part = {"view": "compact", **part}
            checked.append(validate(part))
            if op in UI:
                pkg = part.get("until", part).get("package")
                _package(pkg)
                packages.add(pkg)
        _require(len(families) == 1 and len(packages) <= 1, "한 앱 또는 설정만 묶으세요.")
        req["steps"] = checked
    elif a == "ui_snapshot":
        _require(req.get("view", "compact") == "compact")
        req["view"] = "compact"
    elif a == "ui_find":
        _selector(req["selector"])
    elif a == "ui_wait":
        _predicate(req["until"])
        t = req.setdefault("timeout_ms", 3000)
        _require(type(t) is int and 100 <= t <= 10000)
    elif a == "ui_read_list":
        _selector(req["within"])
        if "group" in req:
            _selector(req["group"], True)
        for key, low, high in (("max_items", 1, 100), ("max_scrolls", 0, 5)):
            n = req.setdefault(key, high)
            _require(type(n) is int and low <= n <= high)
        _require(req.setdefault("coverage", "bounded") in ("bounded", "to_end"))
        if "stop_on" in req:
            _require(req["coverage"] == "bounded" and isinstance(req["stop_on"], str)
                     and 0 < len(req["stop_on"]) <= 512)
    elif a == "reply_targets":
        _package(req["package"])
    elif a in REPLIES:
        token = req.get("ticket", req.get("reply_ref"))
        _require(isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token))
        if a == "reply_prepare":
            _require(isinstance(req["text"], str) and req["text"].strip() and len(req["text"]) <= 2000)
    return req


def plan_readback(request, value):
    """Check ordered, request-bound observations. A successful transport alone is insufficient."""
    parts = steps(request)
    evidence = value.get("steps")
    if (not isinstance(evidence, list) or len(evidence) != len(parts)
            or value.get("plan_sha256") != fingerprint(request)):
        return False
    for number, (part, row) in enumerate(zip(parts, evidence), 1):
        if (not isinstance(row, dict) or row.get("step") != number or row.get("action") != part["action"]
                or row.get("request_sha256") != fingerprint(part) or row.get("status") != "completed"):
            return False
        result = row.get("observation")
        if not isinstance(result, dict) or row.get("observation_sha256") != fingerprint(result):
            return False
        a = part["action"]
        if a in SETTINGS:
            if not readback(part, result):
                return False
        elif a in UI:
            pkg = part.get("target", part.get("until", part)).get("package")
            if (pkg and pkg != result.get("package")) or not re.fullmatch("[a-f0-9]{64}", str(result.get("snapshot_id"))):
                return False
            if a == "ui_read_list":
                if not list_complete(part, result):
                    return False
            elif a in ("ui_wait", "tap", "app_launch") and result.get("matched") is not True:
                return False
            elif a == "ui_find" and not isinstance(result.get("matches"), list):
                return False
        elif a == "reply_prepare":
            if result.get("state") != "awaiting_owner" or not result.get("ticket"):
                return False
        elif a == "reply_status" and result.get("ticket") != part["ticket"]:
            return False
        elif a == "reply_targets" and not isinstance(result.get("items"), list):
            return False
    return True


def list_complete(part, result):
    items = result.get("items")
    if not isinstance(items, list) or len(items) > part["max_items"]:
        return False
    reason = result.get("stopped_by")
    if "stop_on" in part:
        return reason == "target_found" and bool(items) and items[-1]["text"] == part["stop_on"]
    if result.get("reached_end") is True and reason == "end":
        return True
    return part["coverage"] == "bounded" and (
        (reason == "max_items" and len(items) == part["max_items"]) or
        (reason == "max_scrolls" and result.get("scrolls") == part["max_scrolls"]))


def request_only(request):
    return request["action"] in REQUEST_ONLY or (request["action"] in {"tap", "back"} and not request.get("expect"))


def condition(action, request=None):
    if action == "sequence" or action in REPLIES or action == "ui_read_list":
        parts = steps(request) if request else []
        front = any(s["action"] in UI | REPLIES for s in parts) if parts else True
        changes = any(s["action"] not in READS and not (
            s["action"] == "ui_read_list" and s.get("max_scrolls") == 0) for s in parts)
        return {"needs_front": front, "shared_state": changes if parts else True,
                "isolated_resources": [], "verification_scope": {
                    "sequence": "ordered_steps", "reply_prepare": "owner_review_pending",
                    "ui_read_list": "observed_rows"}.get(action, "notification_observation")}
    if action in UI:
        scope = ("accessibility_snapshot" if action == "ui_snapshot" else
                 "ui_dispatch_observed" if request and request_only(request) else
                 "focused_text_readback" if action == "type_text" else "ui_postcondition")
        return {"needs_front": True, "shared_state": action not in READS,
                "isolated_resources": [], "verification_scope": scope}
    scope = ("request_only" if action in REQUEST_ONLY else
             "sensor_sample" if action == "sensor" else
             "os_state_readback" if action in READS else
             "torch_callback_readback" if action == "torch" else
             "screen_interactive_readback" if action.startswith("screen_") else
             "os_setting_readback")
    return {"needs_front": False, "shared_state": action not in READS,
            "isolated_resources": [], "verification_scope": scope}


def validate(request):
    if not isinstance(request, dict):
        raise ValueError("요청은 객체여야 합니다.")
    action = request.get("action", "status")
    if not isinstance(action, str) or action not in REQUIRED:
        raise ValueError("지원하지 않는 Android OS 동작입니다.")
    if set(request) - {"action", *REQUIRED[action], *OPTIONAL.get(action, [])}:
        raise ValueError("이 동작이 받지 않는 인수가 있습니다.")
    if any(k not in request for k in REQUIRED[action]):
        raise ValueError("필수 인수가 없습니다: " + ", ".join(REQUIRED[action]))
    out = {**request, "action": action}
    ranges = {"volume": ("value", 0, 1000), "volume_step": ("value", -1, 1),
              "brightness": ("value", 1, 255), "timeout": ("seconds", 15, 600),
              "vibrate": ("duration_ms", 1, 1000)}
    if action == "vibrate":
        out.setdefault("duration_ms", 200)
    if action in ranges:
        key, low, high = ranges[action]
        if type(out[key]) is not int or not low <= out[key] <= high:
            raise ValueError(f"{key}는 {low}~{high} 정수입니다.")
    if action == "volume_step" and out["value"] == 0:
        raise ValueError("음량 단계 변경은 -1 또는 1입니다.")
    if "enabled" in out and type(out["enabled"]) is not bool:
        raise ValueError("enabled는 true 또는 false입니다.")
    if action in AUDIO:
        out.setdefault("stream", "music")
        if out["stream"] not in ("music", "alarm", "ring", "notification"):
            raise ValueError("음량 종류는 music/alarm/ring/notification입니다.")
    if action == "sensor" and out["sensor"] not in SENSORS:
        raise ValueError("지원하지 않는 센서입니다.")
    if "camera_id" in out and (not isinstance(out["camera_id"], str)
                               or not out["camera_id"] or len(out["camera_id"]) > 128):
        raise ValueError("조회한 camera_id 문자열을 지정하세요.")
    if action in UI:
        if "package" in out and (not isinstance(out["package"], str) or
                not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", out["package"])):
            raise ValueError("package에는 실행할 앱의 정확한 패키지 이름을 지정하세요.")
        if "snapshot_id" in out and (not isinstance(out["snapshot_id"], str) or
                not re.fullmatch(r"[a-f0-9]{64}", out["snapshot_id"])):
            raise ValueError("ui_snapshot으로 읽은 snapshot_id를 지정하세요.")
        for key in ("ref", "x", "y"):
            if key in out and (type(out[key]) is not int or not 0 <= out[key] <= 100000):
                raise ValueError(key + "는 0 이상의 정수입니다.")
        if action == "tap" and not (("ref" in out and "x" not in out and "y" not in out) or
                                    ("ref" not in out and "x" in out and "y" in out)):
            raise ValueError("tap은 ref 또는 x/y 중 하나만 지정하세요.")
        if action == "type_text" and (not isinstance(out["text"], str) or len(out["text"]) > 10000):
            raise ValueError("text는 10000자 이하 문자열입니다. 빈 문자열은 입력칸을 비웁니다.")
        if "expect" in out:
            expect = out["expect"]
            if (not isinstance(expect, dict) or not expect or set(expect) - {"package", "text"}
                    or any(not isinstance(v, str) or not v or len(v) > 10000 for v in expect.values())):
                raise ValueError("expect는 package 또는 text의 비어 있지 않은 정확한 관측값입니다.")
    return _validate_plan(out) if extended(out) else out


def screen_context():
    """허브가 자식 환경에 실은 화면 문맥(control_conditions.screen_context JSON). 없으면 None(미상)."""
    raw = os.environ.get("INDIEBIZOS_SCREEN_CONTEXT")
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def failure_code(message):
    """'CODE: 메시지' 관례의 코드 — registered-json/1 어댑터가 failure 객체를 문자열로 전하므로 앞머리에 싣는다."""
    m = re.match(r"^([A-Z][A-Z0-9_]{2,}):", message or "")
    return m.group(1) if m else None


def select_target(args):
    request = validate(args.get("request"))
    target = args.get("target")
    if not isinstance(target, str) or not target.strip() or target == "__local__":
        raise ValueError("INVALID_ARGUMENT: 등록된 Android 폰의 device_id를 명시하세요.")
    rows = [r for r in args.get("limbs", []) if isinstance(r, dict) and r.get("device_id") == target]
    if len(rows) != 1:
        raise ValueError("TARGET_NOT_REGISTERED: 등록된 Android 폰 ID를 확인하세요.")
    row = rows[0]
    reg = row.get("registration") or {}
    caps = reg.get("capabilities") or {}
    python = (caps.get("runtimes") or {}).get("python") or {}
    # 거절 사유를 조건별 코드로(긴문장 87회차 L87-3: 다섯 조건이 한 문장이라 어느 것이 막았는지 몰랐다).
    if (caps.get("os") or (row.get("env") or {}).get("os")) != "android":
        raise ValueError("TARGET_NOT_ANDROID: 선택한 손발은 Android 폰이 아닙니다.")
    if row.get("revoked") or row.get("expired") or row.get("invitation"):
        raise ValueError("TARGET_REVOKED: 폐기·만료·초대 상태의 등록입니다. 활성 device_id 를 고르세요.")
    if reg.get("state") != "active" or reg.get("paused"):
        raise ValueError("TARGET_INACTIVE: 등록이 활성이 아니거나 일시 중지 상태입니다.")
    if row.get("connected") is not True:
        raise ValueError("TARGET_NOT_CONNECTED: 폰이 지금 연결돼 있지 않습니다.")
    if caps.get("execution_contract") != 1:
        raise ValueError("CONTRACT_MISMATCH: 폰 앱의 execution_contract 가 1 이 아닙니다.")
    if python.get("ready") is not True:
        raise ValueError("PYTHON_NOT_READY: 폰의 Python 실행 준비가 되지 않았습니다.")
    # needs_front 동작은 사람 화면이 있는 문맥에서만(설계 §6). 문맥은 허브가 환경에 실었고 규칙은 허브 한 곳.
    # 환경 자체가 없으면(허브 밖 직접 실행) 미상이라 막지 않는다 — 허브 경로는 항상 싣는다.
    context = screen_context()
    if condition(request["action"], request)["needs_front"] and context is not None and context.get("available") is not True:
        raise ValueError("SCREEN_CONTEXT_UNAVAILABLE: " + request["action"] + " 은 앞 화면을 요구하는 동작(needs_front)인데 "
                         "현재 실행 문맥(" + str(context.get("origin")) + ")은 " + str(context.get("reason")) + "이라 "
                         "화면을 쓸 수 없습니다. 전송하지 않았습니다. 사용자가 입회한 턴에서 실행하세요.")
    wait = args.get("wait")
    wait = 60 if wait is None else wait
    if type(wait) not in (int, float) or not math.isfinite(wait) or not 0 <= wait <= 240:
        raise ValueError("대기는 0~240초입니다.")
    if extended(request):
        native = caps.get("android_control") or {}
        if not all(native.get(k) == 1 for k in features(request)) or native.get("contract") != 1:
            raise ValueError("CONTROL_UPDATE_REQUIRED: 연속 제어·화면 조회 지원 APK가 필요합니다.")
        return {"target": target, "platform": "android", "request": request, "wait": wait,
                "timeout": 30, "source_path": "~workspace/data/instruments/phone_plan.py",
                "native_control": {**native, "generation": reg.get("generation"), "device": target}}
    filename = ("phone_ui.py" if request["action"] in UI else
                "phone_control.py" if request["action"] in AUDIO else "phone_device.py")
    return {"target": target, "platform": "android", "request": request,
            "source_path": "~workspace/data/instruments/" + filename, "wait": wait, "timeout": 20,
            "native_control": caps.get("android_control") or {}}


def helper_hash():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def prepare(args):
    request = validate(args.get("request"))
    source = args.get("source")
    if not isinstance(source, str) or not source.strip() or len(source.encode()) > 128000:
        raise ValueError("선택한 폰 실행 파일을 읽어 전달하세요.")
    request_id = uuid.uuid4().hex
    digest = hashlib.sha256(source.encode()).hexdigest()
    helper_digest = helper_hash()
    native = args.get("native_control") or {}
    if extended(request):
        sources = {name: (native.get("sources") or {}).get(name) for name in plan_sources(request)}
        if (native.get("contract") != 1 or native.get("helper_sha256") != helper_digest
                or sources["phone_plan.py"] != digest or not all(sources.values())
                or not native.get("generation") or not native.get("device")
                or not all(native.get(k) == 1 for k in features(request))):
            raise ValueError("CONTROL_VERSION_MISMATCH: 등록 세대·제어 부품·APK를 확인하세요.")
        inputs = {"request": request, "request_id": request_id, "helper_sha256": helper_digest,
                  "source_sha256": digest, "sources": sources, "device": native["device"],
                  "generation": native["generation"], "plan_sha256": fingerprint(request)}
        return {**inputs, "platform": "android", "transport": "control", "code": "", "inputs": inputs}
    filename = "phone_ui.py" if request["action"] in UI else "phone_control.py" if request["action"] in AUDIO else "phone_device.py"
    direct = (native.get("contract") == 1 and native.get("helper_sha256") == helper_digest
              and (native.get("sources") or {}).get(filename) == digest)
    # Separate namespaces avoid triggering the primitive's legacy inputs entry point.
    driver = Path(__file__).read_text(encoding="utf-8")
    code = ("_driver = {'__name__': 'android_driver'}\n"
            f"exec(compile({driver!r}, '<android_driver>', 'exec'), _driver)\n"
            f"result = _driver['run_device']({request!r}, {source!r}, "
            f"{request_id!r}, {digest!r})\n")
    return {"request": request, "request_id": request_id, "platform": "android",
            "source_sha256": digest, "helper_sha256": helper_digest, "code": "" if direct else code,
            "transport": "control" if direct else "python", "inputs": {
                "request": request, "request_id": request_id,
                "source_sha256": digest, "helper_sha256": helper_digest}}


def screen_valid(screen):
    return (isinstance(screen, dict) and screen.get("success") is True
            and screen.get("ui_contract") == 1 and isinstance(screen.get("package"), str)
            and bool(screen["package"]) and isinstance(screen.get("snapshot_id"), str)
            and re.fullmatch(r"[a-f0-9]{64}", screen["snapshot_id"]) is not None
            and type(screen.get("width")) is int and screen["width"] > 0
            and type(screen.get("height")) is int and screen["height"] > 0
            and isinstance(screen.get("elements"), list)
            and all(isinstance(n, dict) for n in screen["elements"])
            and screen.get("count") == len(screen["elements"]))


def ui_readback(request, value):
    action = request["action"]
    screen = value.get("screen")
    if not screen_valid(screen):
        return False
    if action == "ui_snapshot":
        return True
    if value.get("dispatched") is not True or not screen_valid(value.get("before")):
        return False
    if action in {"tap", "back", "type_text"} and value["before"]["snapshot_id"] != request["snapshot_id"]:
        return False
    if action == "app_launch":
        return screen["package"] == request["package"]
    if action == "home":
        return bool(value.get("expected_package")) and screen["package"] == value["expected_package"]
    if action == "type_text":
        target = value.get("target_element") or {}
        if (target.get("ref") != request["ref"] or target.get("focused") is not True
                or target.get("editable") is not True or target.get("password") is not False
                or not target.get("path") or screen["package"] != value["before"]["package"]
                or screen.get("window_id") != value["before"].get("window_id")):
            return False
        nodes = [n for n in screen["elements"] if n.get("path") == target["path"]
                 and n.get("resource_id") == target.get("resource_id")]
        return (len(nodes) == 1 and nodes[0].get("text") == request["text"]
                and nodes[0].get("focused") is True and nodes[0].get("editable") is True
                and nodes[0].get("password") is False)
    expect = request.get("expect", {})
    return bool(expect) and all(
        screen["package"] == expected if key == "package" else
        any(n.get("label") == expected for n in screen["elements"])
        for key, expected in expect.items())


def readback(request, value):
    if extended(request):
        return value.get("success") is True and plan_readback(request, value)
    """Check observed values, not just a provider's success/verified bit."""
    action = request["action"]
    if value.get("success") is not True:
        return False
    if action in UI:
        return ui_readback(request, value)
    if action in REQUEST_ONLY:
        return False
    if action in AUDIO:
        actual, maximum, before = (value.get(k) for k in ("actual", "max", "before"))
        if (value.get("stream") != request["stream"] or type(actual) is not int
                or type(maximum) is not int or not 0 <= actual <= maximum):
            return False
        if action == "volume_status":
            return True
        if type(before) is not int or not 0 <= before <= maximum:
            return False
        expected = {"volume": request.get("value"), "volume_mute": 0,
                    "volume_half": before // 2,
                    "volume_step": max(0, min(maximum, before + request.get("value", 0))),
                    "volume_restore": value.get("target")}
        return (value.get("verified") is True and type(expected[action]) is int
                and actual == expected[action])
    if action == "status":
        return (value.get("hardware_control") in (0, 1)
                and type(value.get("screen_on")) is bool and type(value.get("locked")) is bool
                and type(value.get("battery")) is int and isinstance(value.get("capabilities"), dict))
    if action == "sensor":
        sample = value.get("reading") or {}
        values = sample.get("values")
        return (value.get("sensor") == request["sensor"] and isinstance(values, list) and bool(values)
                and all(type(x) in (int, float) and math.isfinite(x) for x in values)
                and type(sample.get("timestamp_ns")) is int and sample["timestamp_ns"] > 0)
    if value.get("verified") is not True:
        return False
    if action == "torch":
        lights = value.get("torches") or []
        selected = request.get("camera_id") or (lights[0].get("id") if lights else None)
        rows = [r for r in lights if r.get("id") == selected]
        return len(rows) == 1 and rows[0].get("enabled") is request["enabled"]
    if action == "brightness":
        return value.get("brightness") == request["value"] and value.get("brightness_auto") is False
    if action in {"brightness_auto", "rotation"}:
        key = "auto_rotate" if action == "rotation" else action
        return value.get(key) is request["enabled"]
    if action == "timeout":
        return value.get("screen_timeout_ms") == request["seconds"] * 1000
    if action in {"screen_on", "screen_off"}:
        return value.get("screen_on") is (action == "screen_on")
    return False


def completion_allowed(request, value, verified):
    if value.get("success") is not True:
        return False
    if verified:
        return True
    if not request_only(request):
        return False
    if request["action"] not in UI:
        return True
    return (value.get("dispatched") is True and screen_valid(value.get("screen"))
            and screen_valid(value.get("before"))
            and value["before"]["snapshot_id"] == request["snapshot_id"])


def run_device(request, source, request_id, digest, bridge=None):
    action = request["action"]
    metadata = {"protocol": PROTOCOL, "platform": "android", "action": action,
                "request_id": request_id, "source_sha256": digest,
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "condition": condition(action, request), "verification_scope": condition(action, request)["verification_scope"]}
    try:
        validate(request)
        namespace = {"__name__": "phone_primitive"}
        exec(compile(source, "<phone_primitive>", "exec"), namespace)
        inputs = {k: v for k, v in request.items() if k != "action"}
        inputs["op"] = AUDIO.get(action, action)
        options = {"verifier": lambda observed: readback(request, observed)} if action in UI else {}
        if bridge is not None and action not in AUDIO:
            options["bridge"] = bridge
        value = namespace["run"](inputs, **options)
        metadata["observed_at"] = datetime.now(timezone.utc).isoformat()
        if not isinstance(value, dict):
            raise ValueError("폰 실행 응답이 객체가 아닙니다.")
        if action in UI and value.get("driver_status") in {"failed", "unknown"}:
            return {**value, **metadata, "success": False, "verified": False}
        verified = readback(request, value)
        success = completion_allowed(request, value, verified)
        return {**value, **metadata, "success": success, "verified": verified,
                "driver_status": "completed" if success else "failed",
                **({} if success else {"error": value.get("error") or "POSTCONDITION_FAILED: 관측값이 요청과 다릅니다."})}
    except Exception as exc:
        # A setter may have succeeded before a later metadata read raised.
        return {**metadata, "success": False, "verified": False,
                "driver_status": "failed" if action in READS else "unknown", "error": str(exc)}


def verify_task(args, context):
    task = args.get("task")
    task = task if isinstance(task, dict) else {}
    out = {k: task.get(k) for k in ("target", "task_ref", "verification", "evidence_ref")}
    out.update(status="unknown", verified=False, result=None, failure=None)

    def fail(message, result=None, status="unknown"):
        return {**out, "status": status, "result": result, "failure": {
            "stage": "verification", "code": failure_code(message), "message": message,
            "next": "같은 작업을 Android제어확인으로 조회하세요. 근거가 없으면 상태만 새로 읽으세요. 변경을 재전송하지 마세요."}}

    try:
        receipts = context.get("receipts", {})
        prepared, accepted = receipts.get("plan_ref", {}), receipts.get("job_ref", {})
        if not prepared.get("available") or not accepted.get("available"):
            return fail("원래 준비·접수 영수증을 읽을 수 없습니다.")
        plan, job = prepared["value"], accepted["value"]
        if (prepared.get("producer") != "Android제어부품" or accepted.get("action") != "limbs:guestpc"
                or plan.get("helper_sha256") != helper_hash()):
            return fail("원래 검증기 또는 접수 근거가 다릅니다.")
        verification = {k: plan[k] for k in ("request", "request_id", "platform", "source_sha256")}
        if (task.get("verification") != verification or not job.get("task_ref")
                or task.get("task_ref") != job.get("task_ref") or task.get("target") != job.get("limb")
                or job.get("request_id") != plan["request_id"]):
            return fail("원래 요청·대상·작업 참조와 다릅니다.")
        # Only the hub-side verifier imports the shared stdlib contract.
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend' / 'base'))
        from operation_effects import carried, verified_result
        # 접수 영수증의 task_ref 로 허브가 회수한 원장 관측. 없으면(구형 문맥) 접수 영수증만의 제한된 근거다.
        ledger = accepted.get("task") if isinstance(accepted.get("task"), dict) else None
        transport, conflict = carried(job, ledger)
        if conflict:
            return fail("TRANSPORT_CONFLICT: 접수 영수증과 원 작업의 기기·세대·요청이 다릅니다 (" + conflict + ")")
        observation = args.get("observation")
        if observation is None:
            return {**out, "status": "pending"}
        if (observation.get("task_ref") != job["task_ref"]
                or observation.get("limb", job["limb"]) != job["limb"]
                or observation.get("request_id", plan["request_id"]) != plan["request_id"]
                or None not in (observation.get("generation"), transport["generation"])
                and observation["generation"] != transport["generation"]):
            return fail("다른 작업의 관측 결과입니다.")
        if ledger is not None:
            # 호출자가 넘긴 결과는 같은 작업인지 대조만 한다. 판정의 근거는 원장의 상태·결과다.
            observation = {**observation, "state": ledger.get("state"), "result": ledger.get("result"),
                           "execution_result": ledger.get("execution_result")}
        state = observation.get("state")
        if state in {"queued", "running", "waiting", "accepted"}:
            return {**out, "status": "pending"}
        result = observation.get("result") or observation.get("execution_result")
        if not isinstance(result, dict) or result.get("success") is not True:
            if isinstance(result, dict) and result.get('side_effects_possible') is False and state == 'failed':
                return fail(result.get('error') or '실행 전 거절됐습니다.', result, 'failed')
            return fail("원격 실행 결과가 불확실합니다: " + str(state), result)
        if plan.get('transport') == 'control' and result.get('execution_mode') != 'native_control':
            return fail('원래 제어 실행 경로와 다릅니다.', result)
        value = result.get("value")
        if value is None and extended(plan["request"]) and isinstance(result.get("value_ref"), dict):
            ref = result["value_ref"]
            raw = task.get("recovered_text")
            if ledger is None or not isinstance(raw, str):
                return fail("CONTROL_VALUE_REF: 원 결과 파일을 회수하고 작업의 recovered_text로 전달하세요.", result)
            content = raw.encode("utf-8")
            if len(content) != ref.get("size") or hashlib.sha256(content).hexdigest() != ref.get("sha256"):
                return fail("CONTROL_VALUE_MISMATCH: 원 결과 파일의 크기나 지문이 다릅니다.", result)
            value = json.loads(raw)
        if not isinstance(value, dict) or any(value.get(k) != v for k, v in {
                "protocol": PROTOCOL, "platform": "android", "action": plan["request"]["action"],
                "request_id": plan["request_id"], "source_sha256": plan["source_sha256"]}.items()):
            return fail("요청과 다른 Android 결과입니다.", result)
        if extended(plan["request"]) and (
                plan.get("device") != job["limb"] or plan.get("generation") != transport.get("generation")
                or value.get("generation") != plan.get("generation")
                or value.get("plan_sha256") != fingerprint(plan["request"])
                or value.get("sources") != plan.get("sources")):
            return fail("CONTROL_PLAN_MISMATCH: 대상·세대·단계 지문을 확인하지 못했습니다.")
        if value.get("driver_status") in {"unknown", "failed"}:
            return fail(value.get("error") or "폰 제어 실패", value, value["driver_status"])
        if state != "succeeded":
            return fail("원격 작업 종료를 확인하지 못했습니다.", value)
        action = plan["request"]["action"]
        verified = readback(plan["request"], value)
        if not completion_allowed(plan["request"], value, verified):
            return fail("POSTCONDITION_FAILED: 결과 재검증에 실패했습니다.", value, "failed")
        if extended(plan["request"]):
            # Only expose work values from the ordered evidence just verified.
            final = value["steps"][-1]["observation"]
            summaries = [{k: v for k, v in row.items() if k != "observation"} for row in value["steps"]]
            for row, summary in zip(value["steps"][:-1], summaries):
                if row["action"] in SETTINGS:
                    summary["observation"] = row["observation"]
            value = {**value, "steps": summaries, **{k: v for k, v in final.items()
                     if k not in value and k not in {"success", "verified"}}}
        value = {**value, "verified": verified, "condition": condition(action, plan["request"]),
                 "verification_scope": condition(action, plan["request"])["verification_scope"]}
        value = verified_result(value, driver="android_control", implementation=__file__,
            requested=({"action": action, "plan_sha256": plan["plan_sha256"]}
                       if extended(plan["request"]) else plan["request"]),
            request_id=plan['request_id'], target=job['limb'],
            scope=value['verification_scope'], transport=transport)
        return {**out, "status": "completed", "verified": verified, "result": value}
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        return fail("준비·접수·관측 근거의 형식이 불완전합니다.")


def run(args, context=None):
    op = args.get("op")
    if op == "contract":
        return {"version": 1, "platforms": ["android"], "actions": REQUIRED, "optional": OPTIONAL,
                "conditions": {a: condition(a) for a in REQUIRED},
                "units": {"volume": "OS integer steps, max from volume_status",
                          "brightness": "1..255", "timeout": "seconds", "tap": "physical screen pixels or snapshot ref"},
                "ui": {"requires": "APK ui_contract:1 + enabled accessibility service",
                       "snapshot_guard": "tap/type_text/back require snapshot_id from ui_snapshot",
                       "type_text": "replace focused editable text; empty clears; passwords rejected",
                       "expect": "tap/back: exact package and/or visible text label, all must match",
                       "verification": "tap/back without expect complete with verified:false"},
                "sequence": {"max_steps": 8, "timeout_seconds": 30, "settings": sorted(SETTINGS),
                             "ui": ["app_launch", "ui_snapshot", "ui_find", "ui_wait", "tap", "ui_read_list"],
                             "selectors": ["label", "resource_id", "cls", "editable", "within"],
                             "tap": "target:{package,selector}, expect:{package,selector|gone}; approved route only",
                             "reply_prepare": "Phone owner must review and send locally. Query reply_status."},
                "recovery": "Query the original task; never replay a mutation automatically."}
    if op == "select":
        return select_target(args)
    if op == "prepare":
        return prepare(args)
    if op == "verify":
        return verify_task(args, context or {})
    raise ValueError("지원하지 않는 드라이버 op입니다.")


if __name__ == "__main__":
    try:
        payload = json.load(sys.stdin)
        value = run(payload["args"], payload.get("context", {}))
        result = {"protocol": "ibl-script/2", "ok": True, "value": value}
    except Exception as exc:
        result = {"protocol": "ibl-script/2", "ok": False, "error": str(exc)}
    text = json.dumps(result, ensure_ascii=False, allow_nan=False)
    destination = os.environ.get("INDIEBIZ_SCRIPT_RESULT")
    if destination:
        path = Path(destination)
        temp = path.with_suffix(".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(path)
    else:
        print(text)
