"""인증된 회원 턴에서 그 회원의 자리로만 봉투를 보낸다 — 자기 기기, 또는 기기에 작업 폴더가 없는 회원(대화창)은
허브의 회원 폴더(member_home, 2026-12-10). 주인의 디스크·기억으로 넘어가는 폴백은 없다."""
import json
import time

import principal
import member_runtime
import phone_jobs


def connected(device_id):
    import limb_keys
    rec = limb_keys.get_by_device(device_id)
    if not rec or rec.get("revoked") or (rec.get("expires_at") and time.time() >= rec["expires_at"]) or not rec.get("approved") or (rec.get("member_pc") or {}).get("enabled") is False:
        return False
    import device_registry
    entry = next((e for e in device_registry.list_live() if e.get("device_id") == device_id), None)
    return bool(entry) and (rec.get("env") or {}).get("mode") == "member"


def home_served(device_id):
    """이 기기의 회원은 허브의 회원 폴더를 자리로 쓰는가(등록이 살아 있는 대화창)."""
    import limb_keys
    import member_home
    rec = limb_keys.get_by_device(device_id)
    if not rec or rec.get("revoked") or (rec.get("expires_at") and time.time() >= rec["expires_at"]) or not rec.get("approved") or (rec.get("member_pc") or {}).get("enabled") is False:
        return False
    return member_home.serves(rec)


def has_body(device_id):
    """회원의 파일·기억이 갈 자리가 있는가 — 연결된 자기 기기, 또는 허브의 회원 폴더."""
    return connected(device_id) or home_served(device_id)


def claim_home_job(p, state):
    if state["cancel"].is_set() or time.monotonic() >= state["deadline"]:
        return {"success": False, "error_type": "cancelled", "error": "종료된 회원 턴"}
    with state["lock"]:
        limit = state["policy"].get("max_jobs_per_turn")
        if limit is not None and state["step"] >= int(limit):
            return {"success": False, "error_type": "limit", "error": "이 턴의 기기 작업 한도에 닿았습니다"}
        state["step"] += 1
        key = f'{p.key()}:{state["task_id"]}:{state["step"]}'
    return key


def record_delivery(state, key, result):
    state.setdefault("delivered_files", []).append({"path": result["path"], "on": "hub_home", "saved": True,
                                                   "sha256": result["sha256"], "request_key": key})
    emit = state.get("on_event")
    if emit:
        emit({"type": "delivered", "request_key": key, "path": result["path"], "on": "hub_home"})


def _home_request(p, state, command):
    import member_home
    key = claim_home_job(p, state)
    if isinstance(key, dict):
        return key
    if command.get("op") == "location":
        # 위치는 이 턴을 시작한 회원 대화창에서만 받는다.
        emit = state.get("on_event")
        if emit:
            result = emit({"type": "request_location", "deadline": state["deadline"]})
            if isinstance(result, dict):
                return result
        return {"success": False, "error": "위치를 요청할 회원 대화창이 없습니다."}
    if command.get("op") == "media":
        # 대화창 회원의 재생기는 대화창 페이지다 — 턴을 지켜보는 대화창이 가져가 튼다(2026-12-10).
        import member_player
        return member_player.request(p.device_id, command)
    result = member_home.execute(p.id, {**command, "task_id": state.get("local_task_id", "")}, state.get("audit_base"),
                                 quota=state["policy"].get("home_quota_bytes"))
    if command.get("op") == "write" and result.get("success") is True:
        record_delivery(state, key, result)
    return result


def deliver_file(source, dest):
    """허브가 턴 안에서 만든 파일을 그 회원의 자리(기기 또는 허브의 회원 폴더)에 놓는다. 영수증을 돌려준다."""
    import base64
    from pathlib import Path
    data = Path(source).read_bytes()
    if len(data) > 32 * 1024 * 1024:
        return {"success": False, "error_type": "size_limit", "error": "파일이 32MB를 넘어 회원에게 전달할 수 없습니다"}
    return request({"op": "write", "path": str(dest), "encoding": "base64",
                    "content": base64.b64encode(data).decode("ascii")})


_MEDIA_PLAYING = {"play": True, "resume": True, "volume": True, "stop": False, "pause": False}


def media_effect(command, result, device):
    """재생 봉투의 회신을 드라이버의 효과 보고로 옮긴다 — 주인 재생과 같은 계약(operation-effect/1).

    회원 기기의 재생기가 돌려준 재생 상태만 확인으로 친다. 회신이 없거나 상태를 말하지 않으면 '알 수 없음'이고,
    바란 상태와 다르면 불일치다. 자원은 그 기기의 재생기다(회원 재생기는 재생 하나하나의 번호를 돌려주지 않는다).
    상태만 묻는 봉투는 효과가 아니므로 보고하지 않는다."""
    action = str(command.get("action") or "")
    if action not in _MEDIA_PLAYING or not isinstance(result, dict):
        return None
    from operation_effects import make
    expected = _MEDIA_PLAYING[action]
    playing = result.get("playing") if result.get("success") is True else None
    reported = isinstance(playing, bool)
    requested = {"operation": action, "playing": expected}
    if command.get("name"):
        requested["name"] = str(command["name"])[:120]
    if "volume" in command:
        requested["volume"] = command["volume"]
    return make(driver="member_media", implementation=__file__,
                resource={"kind": "media_player", "id": device}, scope="player_state",
                requested=requested, actual={"playing": playing} if reported else {},
                checks=[{"name": "player_reported_state", "matched": (playing is expected) if reported else None}],
                target={"device_id": device, "generation": None}, method="client_report",
                reason=None if reported else str(result.get("error_type") or "player_state_not_reported"))


def request(command, timeout=None):
    p, state = principal.current(), member_runtime.current()
    if p.kind != principal.KIND_MEMBER or not state or state["device_id"] != p.device_id:
        return {"success": False, "error_type": "permission", "error": "회원 기기 바인딩 없음"}
    result = (_home_request(p, state, command) if home_served(p.device_id)
              else _device_request(p, state, command, timeout))
    if command.get("op") == "media":
        effect = media_effect(command, result, p.device_id)
        if effect:
            result = {**result, "observation": effect}
    return result


def _device_request(p, state, command, timeout):
    import limb_keys
    rec = limb_keys.get_by_device(p.device_id) or {}
    if rec.get("member_id") and not state.get("body_session"):
        state["body_session"] = rec.get("session", "")
    if state.get("body_session"):
        import limb_keys
        if (limb_keys.get_by_device(p.device_id) or {}).get("session") != state["body_session"]:
            return {"success": False, "error_type": "no_body", "error": "브라우저 연결이 변경됐습니다"}
    if state["cancel"].is_set() or time.monotonic() >= state["deadline"] or not connected(p.device_id):
        return {"success": False, "error_type": "no_body", "error": "회원 기기가 연결되어 있지 않습니다"}
    with state["lock"]:
        limit = state["policy"].get("max_jobs_per_turn")
        if limit is not None and state["step"] >= int(limit):
            return {"success": False, "error_type": "limit", "error": "이 턴의 기기 작업 한도에 닿았습니다"}
        state["step"] += 1
        key = f'{p.key()}:{state["task_id"]}:{state["step"]}'
    envelope = {**command, "request_key": key, "member": True, "task_id": state.get("local_task_id", ""), "body_session": state.get("body_session", "")}
    emit = state.get("on_event")
    if emit and command.get("op") not in {"memory_recall", "memory_save"}:
        emit({"type": "client_action_required", "op": command.get("op"), "request_key": key})
    queue = phone_jobs
    if rec.get("desktop"):
        import member_jobs
        queue = member_jobs
    job = queue.enqueue(p.device_id, json.dumps(envelope, ensure_ascii=False), p.key())
    state["jobs"].add(job)
    deadline = min(state["deadline"], time.monotonic() + float(timeout or state["policy"].get("command_timeout_s", 120)))
    result = None
    while time.monotonic() < deadline and not state["cancel"].is_set():
        result = queue.wait_result(job, timeout=min(1, max(0, deadline-time.monotonic())))
        if result is not None:
            break
    if result is None:
        queue.cancel_pending(job)
        return {"success": False, "error_type": "result_unknown", "request_key": key,
                "error": "결과를 아직 확인하지 못했습니다. 같은 작업을 다시 실행하지 말고 결과를 조회하세요."}
    if not isinstance(result, dict):
        return {"success": False, "error_type": "protocol", "error": "잘못된 손발 결과"}
    if result.get("error") or result.get("state") in ("unknown", "running"):
        result["success"] = False
    if command.get("op") == "write" and result.get("success") is not False and result.get("saved"):
        import hashlib
        import base64
        context = state.get("client_context", {})
        if context.get("capabilities", {}).get("files"):
            try:
                content = base64.b64decode(command.get("content", ""), validate=True) if command.get("encoding") == "base64" else str(command.get("content", "")).encode()
                digest = hashlib.sha256(content).hexdigest()
                if result.get("sha256") != digest or result.get("size") != len(content):
                    return {"success": False, "error_type": "integrity", "error": "기기 저장 영수증이 산출물과 다릅니다"}
            except (ValueError, TypeError):
                return {"success": False, "error_type": "integrity", "error": "기기 저장 영수증 형식 오류"}
        state.setdefault("delivered_files", []).append({"path": result.get("path"), "on": "body", "saved": True,
                                                       "sha256": result.get("sha256"), "request_key": key})
        if emit:
            emit({"type": "delivered", "request_key": key, "path": result.get("path")})
    return result


def translate(mapping, params):
    """값 치환만 한다. eval·액션 이름 분기 없음."""
    if isinstance(mapping, str) and mapping.startswith("$"):
        return params.get(mapping[1:])
    if isinstance(mapping, dict):
        return {k: value for k, v in mapping.items() if (value := translate(v, params)) is not None}
    if isinstance(mapping, list):
        return [translate(v, params) for v in mapping]
    return mapping


def _ibl_exchange(command):
    """Carry this turn's observed file version across IBL read → write.

    The device remains the conditional-write authority. Never fetch a fresh hash
    at write time: that would authorize overwriting an intervening human edit.
    Paths are exact request paths; changing aliases requires another read.
    """
    import re
    state = member_runtime.current()
    if not state:
        return request(command)
    path = command.get('path')
    key = (state.get('local_task_id'), state.get('body_session'), path)
    if not isinstance(path, str):
        return request(command)
    with state['lock']:
        observed = state.setdefault('ibl_file_versions', {})
        digest = observed.get(key)
    if command.get('op') == 'write' and 'expected_hash' not in command and digest:
        command = {**command, 'expected_hash': digest}
    result = request(command)
    if (command.get('op') == 'read' and result.get('success') is True
            and isinstance(result.get('sha256'), str)
            and re.fullmatch(r'[0-9a-f]{64}', result['sha256'])):
        with state['lock']:
            observed[key] = result['sha256']
    return result


def execute(entry, params):
    from member_files import resolve_references
    try:
        params = resolve_references(params)
    except ValueError as exc:
        return {"success": False, "error_type": "input", "error": str(exc)}
    command = translate(entry["limb_op"], params)
    if entry.get("member_transform"):
        from member_files import transform
        return transform(entry, params, command, _ibl_exchange)
    if command["op"] == "write" and "content" not in command:
        content = params.get("_prev_result")
        if content is None:
            return {"success": False, "error_type": "input", "error": "content 또는 직전 파이프 결과가 필요합니다"}
        command["content"] = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    result = _ibl_exchange(command)
    if result.get("success") is False:
        return result
    if command["op"] == "read" and "content" in result:
        return result["content"]
    if command["op"] == "list":
        items = result.get("items", result.get("files", []))
        # 구형 기기가 모르는 옵션을 무시해도 요청한 내용 지문을 얻었다고 보고하지 않는다.
        if command.get("hash"):
            import re
            if not isinstance(items, list) or any(not isinstance(row, dict) or 'sha256' not in row or
                   (row.get('sha256') is None and not
                    (row.get('is_dir') or row.get('dir') is True or row.get('type') == 'directory')) or
                   (row.get('sha256') is not None and not re.fullmatch(r'[0-9a-f]{64}', str(row['sha256'])))
                   for row in items):
                return {"success": False, "error_type": "unsupported",
                        "error": "이 기기의 파일 목록은 요청한 SHA-256 내용 지문을 제공하지 않았습니다."}
        return {"items": items}
    return result
