"""회원의 그림 생성·편집 — 허브가 턴 안의 임시 자리에 그려 회원의 자리(자기 기기, 또는 허브의 회원 폴더)에 놓는다.

그리는 길은 주인과 같은 핸들러다(기본 ChatGPT 구독, Gemini 는 model:"gemini"·quality 로 고른 때). 다른 것은 파일이 놓이는 자리뿐이다 —
주인 턴의 그림은 프로젝트 outputs/ 에 남지만 회원의 그림은 회원의 것이라 images/<이름>으로 간다(논문 내려받기
member_paper 와 같은 길). 고칠 원본(input_image)은 회원의 자리에 있는 파일만 받고, 허브 경로·api_key 는 넘기지 않는다.
"""
import base64
import json
import uuid
from pathlib import Path

from common.pkg_utils import load_singleton

MAX_BYTES = 32 * 1024 * 1024
_PICTURES = (".png", ".jpg", ".jpeg", ".webp")
_PASSED = ("prompt", "model", "quality", "aspect_ratio", "image_size", "style_preset")


def _fail(text, kind="input"):
    return {"success": False, "error_type": kind, "error": text}


def _clean(text, workspace):
    """핸들러·Codex 의 오류 문구에서 허브 경로와 주인의 키 값을 가린다."""
    text = str(text).replace(str(workspace), "").replace(str(Path.home()), "~")
    try:
        from member_profile import scrub
        text = scrub(text)
    except Exception:
        pass
    return text[:500]


def _originals(params, exchange, workspace):
    """input_image(회원의 자리에 있는 그림 경로, 하나 또는 목록)를 임시 자리로 받는다 → (경로 목록, 실패)."""
    wanted = params.get("input_image") or params.get("input_image_path") or []
    if isinstance(wanted, str):
        wanted = [wanted]
    if not isinstance(wanted, list) or len(wanted) > 4:
        return None, _fail("input_image 는 회원 폴더의 그림 경로 하나 또는 4개까지의 목록입니다")
    local = []
    for index, raw in enumerate(wanted):
        if not isinstance(raw, str) or not raw or Path(raw).suffix.lower() not in _PICTURES:
            return None, _fail("input_image 는 png·jpg·webp 그림 파일의 경로여야 합니다")
        got = exchange({"op": "read", "path": raw, "encoding": "base64"})
        if got.get("success") is not True:
            return None, got
        content = got.get("content", "")
        if not isinstance(content, str) or len(content) > (MAX_BYTES + 2) // 3 * 4:
            return None, _fail("원본 그림이 32MB를 넘습니다", "size_limit")
        path = Path(workspace) / f"original_{index}{Path(raw).suffix.lower()}"
        path.write_bytes(base64.b64decode(content, validate=True))
        local.append(str(path))
    return local, None


def generate(params, command, exchange, workspace):
    if not isinstance(params.get("prompt"), str) or not params["prompt"].strip():
        return _fail("prompt 는 필수입니다")
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    originals, failure = _originals(params, exchange, workspace)
    if failure is not None:
        return failure
    # 이름만 받는다 — 폴더는 회원 폴더의 images/ 로 정해져 있다. 그리는 쪽은 PNG 를 낸다.
    stem = Path(str(params.get("output_path") or "")).stem or "image_" + uuid.uuid4().hex[:8]
    name = stem + ".png"
    wanted = {k: params[k] for k in _PASSED if params.get(k) is not None}
    wanted["output_path"] = name
    if originals:
        wanted["input_image"] = originals
    handler = load_singleton(__file__, "gemini_image", module_key="mp_member_gemini_image")
    try:
        result = handler.generate_gemini_image(wanted, str(workspace))
        if isinstance(result, str):
            result = json.loads(result)
    except Exception as exc:
        return _fail("그림을 만들지 못했습니다: " + type(exc).__name__, "conversion")
    if not isinstance(result, dict) or result.get("success") is not True:
        return _fail(_clean((result or {}).get("error") if isinstance(result, dict) else "그림을 만들지 못했습니다",
                            workspace), "conversion")
    local = Path(result["path"])
    if not local.is_file() or workspace.resolve() not in local.resolve().parents:
        return _fail("만든 그림을 찾지 못했습니다", "conversion")
    size = local.stat().st_size
    if size > MAX_BYTES:
        return _fail("그림이 32MB를 넘어 회원 폴더로 옮길 수 없습니다", "size_limit")
    dest = "images/" + name
    receipt = exchange({"op": "write", "path": dest, "encoding": "base64",
                        "content": base64.b64encode(local.read_bytes()).decode("ascii")})
    local.unlink()
    for path in originals:
        Path(path).unlink(missing_ok=True)
    if receipt.get("success") is not True:
        return receipt   # 승인 거절·용량 한도를 성공으로 바꾸지 않는다
    path = receipt.get("path", dest)
    out = {"success": True, "path": path, "bytes": size, "saved": True, "model": result.get("model"),
           "files": [{"path": path, "bytes": size, "on": "body"}],
           "message": f"그림을 회원 폴더의 {path} 에 저장했습니다. 답변에 ![그림]({path}) 을 적으면 대화창에 그림이 보입니다."}
    for key in ("format", "width", "height", "not_applied", "note", "seconds"):
        if result.get(key):
            out[key] = result[key]
    # 그린 그림은 주인 턴처럼 결과와 함께 모델의 눈에 간다 — 없으면 그림을 보려고 파일 읽기를 또 부른다.
    # 봉투의 허브 경로는 넘기지 않는다.
    seen = result.get("image_data")
    if isinstance(seen, dict) and isinstance(seen.get("b64"), str) and seen["b64"]:
        out["image_data"] = {"b64": seen["b64"], "media_type": seen.get("media_type", "image/png")}
    return out
