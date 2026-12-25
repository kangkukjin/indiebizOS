"""공통 회원 러너의 기기 도구 어댑터. 판단 루프와 도구 실행은 기존 관문을 쓴다."""
import member_runtime

FILES = {
    'read_file': ('read', '회원 작업 폴더의 파일을 읽는다. 쓰기 전 sha256을 보관한다.'),
    'list_files': ('list', '회원 작업 폴더 안의 파일과 하위 폴더 목록.'),
    'find_files': ('file_find', '회원 폴더에서 파일 이름 패턴으로 검색.'),
    'search_files': ('grep', '회원 폴더의 파일 내용에서 문자열 검색.'),
    'write_file': ('write', '회원 폴더에 파일 저장. 기존 파일은 읽을 때의 sha256을 expected_hash에 반드시 넣는다. 새 파일은 missing. 로컬 승인과 변경 전 사본 보관.'),
    'edit_file': ('file_edit', '회원 파일의 고유한 문자열을 바꾼다. 로컬 승인 필요.'),
}
PC_ACTIONS = {
    "list": ("offset",), "read": (), "stat": (), "mkdir": (), "import": (),
    "write": ("content", "expected_hash"), "edit": ("old_string", "new_string", "expected_hash"),
    "export": ("hub_path", "expected_hash"), "delete": ("expected_hash",),
}
NAMES = set(FILES) | {'computer', 'pc_folder'}


SEEN_AS_PICTURE = ' 사진(JPEG·PNG·WebP·GIF)은 그림으로 보여 준다. 지난 대화에 첨부된 사진도 그 경로로 다시 본다.'
_PICTURE_LIMIT = 32 * 1024 * 1024
_PICTURE_SEND = 3_500_000      # 이보다 크면 줄여서 보낸다 — 모델이 받는 그림 한 장의 상한 안쪽


def _picture_type(head):
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    return 'image/gif' if head[:6] in (b'GIF87a', b'GIF89a') else ''


def _picture(raw, state):
    """허브의 회원 폴더에 있는 사진을 그림으로 읽는다. 사진이 아니면 None — 글자 읽기가 맡는다.

    첨부 이미지 도구는 사진을 올린 그 턴에만 있다. 다음 턴이 앞 사진을 다시 보는 길은 파일 읽기다(2026-12-25)."""
    import base64
    import hashlib
    import member_home
    import principal
    from member_bridge import claim_home_job, home_served
    p = principal.current()
    if p.kind != principal.KIND_MEMBER or not home_served(p.device_id):
        return None
    try:
        path = member_home.file_path(p.id, raw, state.get('audit_base'))
        with path.open('rb') as file:
            media = _picture_type(file.read(12))
    except (ValueError, OSError):
        return None      # 없는 파일·폴더 밖 경로의 사유는 글자 읽기가 말한다
    if not media:
        return None
    key = claim_home_job(p, state)
    if isinstance(key, dict):
        return key
    if path.stat().st_size > _PICTURE_LIMIT:
        return {'success': False, 'error_type': 'size_limit', 'error': '사진이 32MB를 넘습니다'}
    data = path.read_bytes()
    digest, sent = hashlib.sha256(data).hexdigest(), data
    if len(data) > _PICTURE_SEND:
        import io
        from PIL import Image, ImageOps
        try:
            with Image.open(io.BytesIO(data)) as original:
                image = ImageOps.exif_transpose(original).convert('RGB')
        except (OSError, ValueError, Image.DecompressionBombError):
            return {'success': False, 'error_type': 'read_failed', 'error': '사진을 열지 못했습니다'}
        image.thumbnail((2560, 2560))
        shrunk = io.BytesIO()
        image.save(shrunk, 'JPEG', quality=85)
        sent, media = shrunk.getvalue(), 'image/jpeg'
    return {'success': True, 'path': raw, 'sha256': digest, **({'resized': True} if sent is not data else {}),
            'image_data': {'b64': base64.b64encode(sent).decode('ascii'), 'media_type': media}}


def _pc_tool():
    fields = {field: {"type": "string"} for group in PC_ACTIONS.values() for field in group}
    fields.update(action={"type": "string", "enum": list(PC_ACTIONS)},
                  path={"type": "string"}, offset={"type": "integer", "minimum": 0})
    return {
        "name": "pc_folder",
        "description": (
            "현재 대화에 연결한 회원 PC의 실제 작업 폴더 전용. path는 / 구분 상대 경로. "
            "list는 폴더(.부터, 다음 페이지 offset), read는 UTF-8 128KiB까지, stat은 파일 sha256. "
            "mkdir은 폴더 하나 생성. write는 UTF-8 content 전체, edit는 고유 old_string을 new_string으로 교체. "
            "import는 파일 사본을 허브 내 파일에 올리고 hub_path를 반환. export는 허브 hub_path를 PC에 저장. "
            "전송·판본 검사 최대 20MiB. write/edit/export/delete는 expected_hash 필수 "
            "(신규 missing, 기존 read/stat/import의 sha256). delete는 파일 하나만. 변경은 회원이 확인한다."
        ),
        "input_schema": {"type": "object", "properties": fields, "required": ["action", "path"]},
    }


def _pc_request(args, state):
    import re
    action = args.get("action")
    path = args.get("path")
    if (not isinstance(action, str) or action not in PC_ACTIONS or not isinstance(path, str)
            or not 0 < len(path) <= 400):
        return {"success": False, "error": "작업과 상대 경로를 확인하세요."}
    command = {"op": "pc_folder", "action": action, "path": path}
    for field in PC_ACTIONS[action]:
        value = args.get(field)
        if field == "offset":
            if value is None:
                continue
            valid = type(value) is int and value >= 0
        else:
            valid = isinstance(value, str) and len(value) <= 131072
            if valid and field == "expected_hash":
                valid = bool(re.fullmatch(r"missing|[0-9a-f]{64}", value))
            if valid and field in ("old_string", "hub_path"):
                valid = bool(value)
        if not valid:
            return {"success": False, "error": f"{field} 값이 필요하거나 올바르지 않습니다."}
        command[field] = value
    # PC 폴더의 핸들은 이 턴을 시작한 페이지에만 있다. 일반 IBL 파일 요청으로 보내지 않는다.
    import principal
    from member_bridge import claim_home_job, home_served
    p = principal.current()
    emit = state.get("on_event")
    if (p.kind != principal.KIND_MEMBER or state.get("device_id") != p.device_id
            or not getattr(emit, "pc_folder", False) or not home_served(p.device_id)):
        return {"success": False, "error": "현재 대화에 연결된 PC 작업 폴더가 없습니다."}
    key = claim_home_job(p, state)
    if isinstance(key, dict):
        return key
    return emit({"type": "pc_folder", "command": command, "deadline": state["deadline"]})


def definitions(state):
    tools = []
    if getattr(state.get('on_event'), 'pc_folder', False) and state.get('files_available'):
        tools.append(_pc_tool())
    if state.get('files_available'):
        from member_bridge import home_served
        on_hub = home_served(state.get('device_id'))
        for name, (_, description) in FILES.items():
            if name == 'read_file' and on_hub:
                description += SEEN_AS_PICTURE
            properties = {'path': {'type': 'string'}}
            required = ['path']
            if name in ('find_files', 'search_files'):
                properties['pattern'] = {'type': 'string'}
                required.append('pattern')
            if name == 'write_file':
                properties.update(content={'type': 'string'}, expected_hash={'type': 'string'})
                required += ['content', 'expected_hash']
            if name == 'edit_file':
                properties.update(old_string={'type': 'string'}, new_string={'type': 'string'},
                                  replace_all={'type': 'boolean'})
                required += ['old_string', 'new_string']
            if getattr(state.get("on_event"), "pc_folder", False):
                description = "허브 ‘내 파일’ 전용. PC 작업 폴더는 pc_folder 사용. " + description
            tools.append({'name': name, 'description': description,
                          'input_schema': {'type': 'object', 'properties': properties, 'required': required}})
    if state.get('screen_available'):
        tools.append({'name': 'computer', 'description': '회원 PC의 화면 캡처와 마우스/키보드. 각 작업은 로컬 승인과 OS 권한 필요. 좌표는 직전 캡처 기준. 중앙 PC 화면에 접근하지 않는다.',
                      'input_schema': {'type': 'object', 'properties': {
                          'action': {'type': 'string', 'enum': ['screen', 'click', 'move', 'type', 'key', 'scroll', 'drag']},
                          **{k: {'type': 'integer'} for k in ('x', 'y', 'x2', 'y2', 'amount')},
                          **{k: {'type': 'string'} for k in ('text', 'key', 'direction', 'button')}}, 'required': ['action']}})
    return tools


def execute(name, args):
    from member_bridge import request
    state = member_runtime.current() or {}
    capability = 'screen_available' if name == 'computer' else 'files_available'
    if not state.get('local_task_id') or not state.get(capability):
        return {'success': False, 'error_type': 'permission', 'error': '회원 기기의 기능 허용이 필요합니다'}
    if name == 'pc_folder':
        return _pc_request(args, state)
    if name == 'computer':
        op = args.get('action')
        if op not in {'screen', 'click', 'move', 'type', 'key', 'scroll', 'drag'}:
            return {'success': False, 'error': 'unsupported_action'}
        command = {k: v for k, v in args.items() if k in {'x', 'y', 'x2', 'y2', 'amount', 'text', 'key', 'direction', 'button'}}
    else:
        if name == 'read_file':
            seen = _picture(args.get('path'), state)
            if seen is not None:
                return seen
        op = FILES[name][0]
        command = {k: v for k, v in args.items() if k in {'path', 'pattern', 'content', 'expected_hash', 'old_string', 'new_string', 'replace_all'}}
    return request({'op': op, **command}, timeout=250)
