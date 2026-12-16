""".env 또는 키체인에 등록된 ipTIME 한 대를 관리한다. 원본 응답·비밀값은 IBL에 전달하지 않는다."""
import re
import sqlite3

from common.pkg_utils import load_singleton

local = load_singleton(__file__, "iptime_local")
client = load_singleton(__file__, "iptime_client")
history = load_singleton(__file__, "iptime_history")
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


def _change(router, op, args):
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


def _history(router, op, args):
    try:
        if op == "record":
            return history.record(args["gateway"], local.profile, client, _read)
        return history.lookup(op, args)
    except (OSError, sqlite3.Error):
        raise RouterError("로컬 접속 이력 저장소를 열거나 갱신할 수 없습니다.") from None


_OP_DISPATCHERS = {"iptime_op": {
    "status": _read, "devices": _read, "leases": _read, "wifi": _read, "forwards": _read,
    "record": _history, "history": _history, "usage": _history,
    "capabilities": _capabilities, "name": _current, "led": _current,
    "rename": _change, "set_led": _change, "reboot": _change,
}}
_OP_DEFAULTS = {"iptime_op": "status"}


def execute(tool_input, context):
    try:
        tool = context.tool_name
        op = tool_input.get("op", _OP_DEFAULTS.get(tool))
        if tool not in _OP_DISPATCHERS or not isinstance(op, str) or op not in _OP_DISPATCHERS[tool]:
            raise RouterError("알 수 없는 공유기 작업입니다.")
        args = {k: v for k, v in tool_input.items() if not k.startswith("_") and k != "op"}
        if op in ("history", "usage", "record"):
            if op == "record":
                if set(args) != {"gateway"} or not isinstance(args["gateway"], str):
                    raise RouterError("record는 수집기가 확인한 gateway만 받습니다.")
            elif set(args) - {"days", "query"}:
                raise RouterError("history와 usage는 days와 query만 받습니다.")
            return _OP_DISPATCHERS[tool][op](None, op, args)
        expected = {"rename": {"name"}, "set_led": {"enabled"}}.get(op, set())
        if set(args) != expected:
            raise RouterError("rename은 name, set_led는 enabled만 받습니다. 나머지는 op만 지정하세요.")
        if op == "rename" and (not isinstance(args["name"], str)
                               or not re.fullmatch(r"[A-Za-z0-9가-힣][A-Za-z0-9가-힣._-]{0,30}", args["name"])
                               or len(args["name"].encode()) > 31):
            raise RouterError("공유기 이름은 한글·영문·숫자로 시작하고 . _ - 포함 31바이트 이내입니다.")
        if op == "set_led" and not isinstance(args["enabled"], bool):
            raise RouterError("enabled는 true 또는 false입니다.")
        with client.Router(local.profile()) as router:
            result = _OP_DISPATCHERS[tool][op](router, op, args)
        if op in _WRITES:
            return result
        return {"success": True, "items": result, "count": len(result)}
    except RouterError as exc:
        return {"success": False, "error": str(exc)}
