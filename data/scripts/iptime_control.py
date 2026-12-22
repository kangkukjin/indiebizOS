""".env 또는 키체인에 등록된 ipTIME 한 대를 관리한다. 원본 응답·비밀값은 IBL에 전달하지 않는다."""
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("INDIEBIZ_CODE_ROOT") or os.environ.get("INDIEBIZ_BASE_PATH")
            or Path(__file__).resolve().parents[2])
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
import hardware_registry as hardware
import iptime_client as client
import iptime_history as history
import iptime_local as local
RouterError = local.RouterError

# 메서드는 펌웨어마다 다르다. 동일 메서드를 조회와 변경에 쓰는 경우 인자의 유무가 중요하다.
_METHODS = {
    "status": "system/info", "devices": "network/interface/lan/stations",
    "leases": "dhcpd/lease/show", "wifi": "wireless/bss/show",
    "forwards": "portforward/get", "name": "system/name", "led": "led/config",
    "rename": "system/name", "set_led": "led/config", "reboot": "reboot/now",
}
_WRITES = {"rename", "set_led", "reboot"}
_FIELDS = {
    "status": {"model": "model product modelname productname productid",
               "firmware": "firmware version fwversion firmver firmwareversion fwver",
               "uptime": "uptime runningtime", "name": "name hostname sysname systemname"},
    "devices": {"ip": "ip ipaddr ipaddress address ipv4", "mac": "mac macaddr macaddress hwaddr",
                "name": "name hostname alias devicename host", "interface": "interface ifname type band",
                "online": "online connected active"},
    "leases": {"ip": "ip ipaddr ipaddress address ipv4", "mac": "mac macaddr macaddress hwaddr",
               "name": "name hostname host alias desc", "expires": "expire expires leasetime remaining"},
    "wifi": {"ssid": "ssid essid name", "band": "band radio ifname", "channel": "channel chan",
             "enabled": "enabled enable active", "clients": "clients count"},
    "forwards": {"name": "name rulename desc", "protocol": "protocol proto",
                 "ip": "ip ipaddr internalip privateip lanip", "external_port": "externalport extport publicport",
                 "internal_port": "internalport intport privateport", "enabled": "enabled enable active"},
}


def _project(record, fields):
    if not isinstance(record, dict):
        raise RouterError("행 형식이 다릅니다. 이 펌웨어의 결과를 해석할 수 없습니다.")
    flat = {key.lower().replace("_", "").replace("-", ""): value
            for key, value in record.items() if isinstance(value, (int, float, str))}
    return {key: next((flat[k] for k in aliases.split() if k in flat), None)
            for key, aliases in fields.items()}


def _row(op, item):
    row = _project(item, _FIELDS[op])
    if op == "devices":
        info, connection = item.get("info"), item.get("connection")
        if isinstance(info, dict):
            nested = _project(info, _FIELDS[op])
            for key in ("ip", "name"):
                row[key] = row[key] or nested[key]
        if isinstance(connection, dict) and isinstance(connection.get("type"), str):
            row["interface"] = connection["type"]
            link = connection.get(connection["type"])
            if isinstance(link, dict):
                for key in ("port", "bss", "duration", "down_bytes", "up_bytes"):
                    if isinstance(link.get(key), (int, str)):
                        row[key] = link[key]
    if op == "wifi" and isinstance(item.get("band"), list):
        bands = [b for b in item["band"] if isinstance(b, str)]
        row["band"] = ", ".join(bands) or None
    return row


def _read(router, op, args):
    value = router.call(_METHODS[op])
    if op == "status":
        row = _project(value, _FIELDS[op])
        if not row["model"] or not row["firmware"]:
            try:
                product = router.call("product/info")
            except client.Rejected:
                product = None
            if isinstance(product, dict):
                extra = _project(product, _FIELDS[op])
                row["model"] = row["model"] or extra["model"] or extra["name"]
                row["firmware"] = row["firmware"] or extra["firmware"]
        if not any(v is not None for v in row.values()):
            raise RouterError("상태 필드를 해석할 수 없습니다. 펌웨어 호환성을 확인하세요.")
        return [dict(row, address=router.address)]
    if op == "forwards" and isinstance(value, dict) and "user" in value:
        # 16.01.6 분리 응답에서 자동 UPnP 매핑은 사용자 지정 규칙과 구분한다.
        value = value["user"]
    if isinstance(value, dict):
        for key in (op, "items", "list", "stations", "clients", "lease", "bss", "rules", "data"):
            if isinstance(value.get(key), list):
                value = value[key]
                break
    if not isinstance(value, list):
        raise RouterError("목록 형식을 확인할 수 없습니다. 빈 목록으로 간주하지 않습니다.")
    rows = [_row(op, item) for item in value]
    if any(all(v is None for v in row.values()) for row in rows):
        raise RouterError("이 펌웨어의 목록 필드를 해석할 수 없습니다.")
    return rows


def _setting(value, kind):
    # 모르는 필드나 예약 설정이 섞인 복합 객체는 덮어쓰지 않는다.
    if kind == "name":
        if isinstance(value, str):
            return value, str
        if isinstance(value, dict) and set(value) == {"name"} and isinstance(value["name"], str):
            return value["name"], lambda name: {"name": name}
    if kind == "led":
        if isinstance(value, bool):
            return value, bool
        if isinstance(value, dict) and len(value) == 1:
            key, state = next(iter(value.items()))
            if key == "mode" and state in ("on", "off"):
                return state == "on", lambda enabled: {"mode": "on" if enabled else "off"}
            if key in ("active", "enabled", "enable") and type(state) in (int, bool) and state in (0, 1):
                return bool(state), lambda enabled: {key: type(state)(enabled)}
    raise RouterError("설정 구조가 지원 범위와 다릅니다. 설정을 변경하지 않습니다.")


def _current(router, op, args):
    value, _ = _setting(router.call(_METHODS[op]), op)
    return [{"name" if op == "name" else "enabled": value}]


def _capabilities(router, op, args):
    support = {}
    for method in dict.fromkeys(_METHODS.values()):
        support[method] = router.supports(method)
    return [{"op": action, "method_supported": support[method], "change": action in _WRITES}
            for action, method in _METHODS.items()]


def _change(router, op, args, registration):
    method = _METHODS[op]
    if router.supports(method) is not True:
        raise RouterError("이 펌웨어의 API 지원을 확인하지 못해 변경하지 않았습니다.")
    payload = None
    if op == "reboot":
        prompt = "공유기를 재부팅하면 연결된 모든 기기의 통신이 일시 중단됩니다. 진행할까요?"
    else:
        kind, key = ("name", "name") if op == "rename" else ("led", "enabled")
        current = router.call(method)
        old, encode = _setting(current, kind)
        new = args[key]
        if new == old:
            return {"success": True, "changed": False, "verified": True, key: old}
        payload = encode(new)
        prompt = (f"공유기 이름을 ‘{new}’(으)로 바꿀까요? Wi-Fi 이름은 유지됩니다."
                  if kind == "name" else f"공유기 LED를 {'켤까요' if new else '끌까요'}?")
    local.approve(router.address, prompt)
    if _binding(registration["device_id"])["connection"] != registration["connection"]:
        raise RouterError("승인 중 기기 등록이 바뀌었습니다. 다시 조회하세요.")
    if op != "reboot" and router.call(method) != current:
        raise RouterError("승인 중 설정이 바뀌었습니다. 다시 조회하세요.")
    try:
        result = router.call(method, payload)
        if result is False or (isinstance(result, dict) and result.get("success") is False):
            raise client.Rejected("공유기가 변경을 거절했습니다.")
    except client.Rejected:
        raise
    except RouterError:
        return _unknown()
    if op == "reboot":
        return {"success": True, "accepted": True, "verified": False,
                "message": "재부팅 요청에 응답했습니다. 잠시 뒤 status로 가동 시간을 확인하세요."}
    try:
        observed, _ = _setting(router.call(method), kind)
    except RouterError:
        return _unknown()
    if observed != new:
        return _unknown()
    return {"success": True, "changed": True, "verified": True, key: observed}


def _unknown():
    return {"success": False, "verified": False, "effect_unknown": True,
            "error": "변경 결과를 확인하지 못했습니다. 재전송하지 말고 현재 상태를 조회하세요."}


def _history(profile, op, args):
    try:
        if op == "record":
            return history.record(args["gateway"], profile, client, _read)
        if op == "presence":
            return history.presence(args, _registered)
        return history.lookup(op, args)
    except (OSError, sqlite3.Error):
        raise RouterError("로컬 접속 이력 저장소를 열거나 갱신할 수 없습니다.") from None


_READS = {
    "status": _read, "devices": _read, "leases": _read, "wifi": _read, "forwards": _read,
    "capabilities": _capabilities, "name": _current, "led": _current,
}


def _registered():
    """MAC → 등록된 기기. 주소는 여기서만 견주고 결과에는 기기 번호와 이름만 싣는다."""
    found = {}
    for device in hardware.devices():
        if device["approved"]:
            address = history.mac(hardware.connection(device["device_id"])["connection"].get("mac"))
            if address:
                found[address] = {"device_id": device["device_id"], "alias": device["alias"],
                                  "kind": device["registration"]["kind"]}
    return found


def _binding(target):
    if target is None:
        ids = [d["device_id"] for d in hardware.devices()
               if not d["revoked"] and d["registration"]["driver"] == "iptime"]
        if len(ids) != 1:
            raise RouterError("손발 → 네트워크 기기 등록에서 ipTIME 공유기 한 대를 등록하세요.")
        target = ids[0]
    try:
        rec = hardware.connection(target)
    except (ValueError, PermissionError) as exc:
        raise RouterError(str(exc)) from None
    if rec["driver"] != "iptime":
        raise RouterError("ipTIME 공유기를 선택하세요.")
    return rec


def execute(tool_input):
    try:
        op = tool_input.get("op", "status")
        if not isinstance(op, str) or op not in (*_READS, *_WRITES, "record", "history", "usage", "presence"):
            raise RouterError("알 수 없는 공유기 작업입니다.")
        args = {k: v for k, v in tool_input.items() if k not in ("op", "target")}
        rec = _binding(tool_input.get("target"))

        def profile():
            settings = local.profile()
            if urlsplit(settings["address"]).hostname != rec["connection"]["ip"]:
                raise RouterError("손발에 등록된 주소와 공유기 설정이 다릅니다. 연결하지 않았습니다.")
            return settings

        if op in ("record", "history", "usage", "presence"):
            if op == "record":
                if set(args) != {"gateway"} or not isinstance(args["gateway"], str):
                    raise RouterError("record는 수집기가 확인한 gateway만 받습니다.")
            elif op == "presence":
                if set(args) - {"start", "before"}:
                    raise RouterError("presence는 start와 before만 받습니다.")
            elif set(args) - {"days", "query"}:
                raise RouterError("history와 usage는 days와 query만 받습니다.")
            return _history(profile, op, args)
        expected = {"rename": {"name"}, "set_led": {"enabled"}}.get(op, set())
        if set(args) != expected:
            raise RouterError("rename은 name, set_led는 enabled만 받습니다. 나머지는 op만 지정하세요.")
        if op == "rename" and (not isinstance(args["name"], str)
                               or not re.fullmatch(r"[A-Za-z0-9가-힣][A-Za-z0-9가-힣._-]{0,30}", args["name"])
                               or len(args["name"].encode()) > 31):
            raise RouterError("공유기 이름은 한글·영문·숫자로 시작하고 . _ - 포함 31바이트 이내입니다.")
        if op == "set_led" and not isinstance(args["enabled"], bool):
            raise RouterError("enabled는 true 또는 false입니다.")
        with client.Router(profile()) as router:
            if op in _WRITES:
                return _change(router, op, args, rec)
            result = _READS[op](router, op, args)
        return {"success": True, "items": result, "count": len(result)}
    except RouterError as exc:
        return {"success": False, "error": str(exc)}


if __name__ == "__main__":
    try:
        result = execute(json.load(sys.stdin))
    except Exception:
        result = {"success": False, "error": "공유기 작업 결과를 확인할 수 없습니다. 변경을 반복하지 말고 상태를 조회하세요."}
    print(json.dumps(result, ensure_ascii=False))
