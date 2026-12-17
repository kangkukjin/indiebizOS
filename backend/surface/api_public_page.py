"""api_public_page.py — 공개 면의 서빙과 주인 화면 (2026-12-17, 공개 페이지 범용 경로 1단계).

공개 Worker(public-files 와 공유)와 직접 서빙 게이트웨이가 `/p/<슬러그>/...` 요청을 이 라우터로 끌어온다.
  · GET  /pub/page/{slug}  — 면의 화면. 런처 웹 셸을 그대로 쓰고 면의 앱 하나만 주입한다(렌더러 포크 없음 —
                             포털 계기 페이지와 같은 `__PORTAL` 매개변수화).
  · POST /pub/run/{slug}   — 방문자 실행 관문. 등록부가 굳힌 문장의 원문만, 열어 준 자원 안에서만.
보안: X-Showcase-Secret(Worker·게이트웨이만 보유) + 슬러그 일치. 방문자는 익명 주체로 좁혀 실행한다.

주인 화면(공개 경로 아님 — 원격에서는 런처 세션 뒤, `is_public_remote_path` 에 등록하지 않는다):
  · GET  /pub/admin          — 화면
  · GET  /pub/admin/state    — 열린 면과 후보 앱
  · POST /pub/admin/preview  — 이 모드들을 열면 무엇이 열리는가
  · POST /pub/admin/open · /pub/admin/close — ★사람이 보는 화면에서만(human_authority). 공개는 밖을 향한 행위라
                               에이전트 턴·무인 HTTP 가 혼자 열지 못한다.

새 면에 이 파일을 고칠 일은 없다 — 면은 등록부(public_pages.py)의 한 줄이다.
설계: docs/PUBLIC_PAGE_REMAINING_DESIGN_2026_12_17.md
"""
import asyncio
import json
import weakref
from contextlib import nullcontext
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

import public_pages
from face_media import read_limited
from face_gate import _check_secret, _client_ip

router = APIRouter(prefix="/pub", tags=["public-page"])

# 동일한 쓰기 자원에 대한 공개 요청은 원장 번호 읽기부터 append까지 차례로 실행한다.
# 주인 앱이나 다른 프로세스에서의 직접 편집까지 잠그지는 않는다.
_WRITERS = weakref.WeakValueDictionary()


def _write_lock(face):
    if not face["writing"]:
        return nullcontext()
    key = tuple(sorted(tuple(r) for r in face["grant"]["write"])) or face["slug"]
    return _WRITERS.setdefault(key, asyncio.Lock())


_ADMIN_HTML = Path(__file__).resolve().parent.parent / "static" / "public_pages_admin.html"


def _notice(title: str, body: str, status: int) -> HTMLResponse:
    import html
    page = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>" + html.escape(title) + "</title>"
            "<body style='font-family:system-ui;margin:15vh auto;max-width:28rem;padding:0 1.2rem;color:#333'>"
            "<h1 style='font-size:1.2rem'>" + html.escape(title) + "</h1><p>" + html.escape(body) + "</p></body>")
    return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})


# ── 공개 서빙 ───────────────────────────────────────────────────────────────

@router.get("/page/{slug}")
def page(slug: str, x_showcase_secret: str = Header(default="")):
    _check_secret(x_showcase_secret)
    face = public_pages.page_by_slug(slug)
    if not face or not face.get("enabled"):
        return _notice("없는 페이지예요", "주소를 다시 확인해 주세요.", 404)
    inst = public_pages.page_manifest(face)
    if inst is None:
        return _notice("지금은 닫혀 있어요", "주인이 다시 열면 볼 수 있습니다.", 409)
    inst["name"] = face.get("title") or inst.get("name", "")
    from surface_app_shell import app_html
    payload = {"exec": f"/p/{slug}/run", "instrument": inst, "home": f"/p/{slug}/"}
    if face.get("images"):
        payload.update(upload=f"/p/{slug}/blob", interval=face["write_interval_sec"])
    return HTMLResponse(app_html(payload), headers={"Cache-Control": "no-store"})


@router.get("/shell/{name}")
def shell(name: str, x_showcase_secret: str = Header(default="")):
    _check_secret(x_showcase_secret)
    from surface_app_shell import shell_asset
    filename, data = shell_asset()
    if name != filename:
        raise HTTPException(404, "unknown build", headers={"Cache-Control": "no-store"})
    return Response(data, media_type="application/javascript",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


def _denied(e):
    return JSONResponse({"error": e.msg}, status_code=e.status, headers={"Cache-Control": "no-store"})


@router.post("/blob/{slug}")
async def upload(slug: str, request: Request, x_showcase_secret: str = Header(default=""),
                 x_client_ip: str = Header(default="")):
    _check_secret(x_showcase_secret)
    ip = _client_ip(request, x_client_ip)
    try:
        face = await asyncio.to_thread(public_pages.image_page, slug)
        data = await read_limited(request)
        blob_id = await asyncio.to_thread(public_pages.save_blob, face, ip, data)
    except public_pages.Denied as e:
        await asyncio.to_thread(public_pages.audit, f"deny:{ip}", slug, "blob", False, e.msg)
        return _denied(e)
    await asyncio.to_thread(public_pages.audit, f"guest:{ip}", slug, "blob", True, blob_id)
    return {"success": True, "path": blob_id}


def _image(slug, blob_id, public):
    try:
        if public:
            public_pages.image_page(slug)
        path = public_pages.blob_path(slug, blob_id)
    except public_pages.Denied as e:
        return _denied(e)
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, "no image")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400" if public else "private, no-store"})


@router.get("/blob/{slug}/{blob_id}")
def image(slug: str, blob_id: str, x_showcase_secret: str = Header(default="")):
    _check_secret(x_showcase_secret)
    return _image(slug, blob_id, True)


@router.get("/admin/blob/{slug}/{blob_id}")
def owner_image(slug: str, blob_id: str):
    return _image(slug, blob_id, False)


@router.post("/run/{slug}")
async def run(slug: str, request: Request, x_showcase_secret: str = Header(default=""),
              x_client_ip: str = Header(default="")):
    _check_secret(x_showcase_secret)
    try:
        body = json.loads(await read_limited(request, 64 * 1024))
        if not isinstance(body, dict):
            raise ValueError()
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="bad json")
    code = str(body.get("code", ""))
    if not code:
        raise HTTPException(status_code=400, detail="code required")
    inputs = body.get("inputs") if isinstance(body.get("inputs"), dict) else {}
    declared = body.get("declared_inputs") if isinstance(body.get("declared_inputs"), list) else []
    ip = _client_ip(request, x_client_ip)
    try:
        face = await asyncio.to_thread(public_pages.authorize, slug, code, inputs, declared, ip)
    except public_pages.Denied as e:
        await asyncio.to_thread(public_pages.audit, f"deny:{ip}", slug, code, False, note=e.msg)
        return JSONResponse({"error": e.msg}, status_code=e.status)

    # 방문자는 주인이 아니다 — 익명 주체로 좁혀서 돌린다(회상·그랜트·주인 전용 낱말이 열리지 않는다).
    # surface='web': 보고 있는 곳이 방문자의 브라우저다. origin='portal': 무신원 직접 호출의 기본(origin='user' =
    # 주인의 직접 명령)을 막는다 — 포털 실행 게이트와 같은 자리.
    try:
        async with _write_lock(face):
            return await _execute(slug, code, inputs, declared, ip)
    except HTTPException as e:
        await asyncio.to_thread(public_pages.audit, f"guest:{ip}", slug, code, False, note=str(e.detail)[:100])
        return JSONResponse({"error": "실행 중 문제가 생겼어요 — 잠시 후 다시 시도해 주세요"}, status_code=500)


async def _execute(slug, code, inputs, declared, ip):
    import principal as _principal
    with _principal.narrow(_principal.ANONYMOUS, "public-page/run"):
        from api_ibl import execute_ibl_code, IBLRequest
        result = await execute_ibl_code(IBLRequest(code=code, project_id="앱모드", surface="web",
                                                   origin="portal", edition=2, inputs=inputs,
                                                   declared_inputs=declared))
    # 실행 원장·재개 정보에는 중간 단계의 원본 행과 로컬 경로가 들어 있다.
    success = bool(result.get("success"))
    await asyncio.to_thread(public_pages.audit, f"guest:{ip}", slug, code, success)
    if not success:
        return {"success": False, "error": "처리하지 못했습니다. 입력한 내용을 확인해 주세요."}
    return {"edition": 2, "success": True, "value": result.get("value")}


# ── 주인 화면 ───────────────────────────────────────────────────────────────

class _Selection(BaseModel):
    app: str
    modes: List[str]
    images: bool = False


class _Limits(BaseModel):
    guest_daily: Optional[int] = None
    global_daily: Optional[int] = None
    guest_write_daily: Optional[int] = None
    write_interval_sec: Optional[int] = None


class _Open(_Selection, _Limits):
    title: str = ""
    digest: str = ""


class _Close(BaseModel):
    slug: str


class _Reopen(_Close):
    digest: str


class _Settings(_Close, _Limits):
    pass


class _Block(_Close):
    mark: str
    block: bool = True


def _card(page):
    return {k: v for k, v in {**public_pages.DEFAULT_LIMITS, **page}.items() if k != "salt"}


def _public_base() -> str:
    try:
        import public_face
        return str(public_face.get_public_base() or "").rstrip("/")
    except Exception:
        return ""


@router.get("/admin")
def admin():
    return FileResponse(str(_ADMIN_HTML), media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-store"})


@router.get("/admin/state")
def admin_state():
    state = public_pages.load()
    base = _public_base()
    pages = []
    for face in state["pages"]:
        pages.append({**_card(face), "url": f"{base}/p/{face['slug']}/" if base else f"/p/{face['slug']}/",
                      "stale": public_pages.page_manifest(face) is None,
                      "missing": public_pages.manifest(face["app"], face["modes"]) is None,
                      "usage_today": public_pages.usage_today(face["slug"])})
    return {"pages": pages, "defaults": public_pages.DEFAULT_LIMITS, "candidates": public_pages.candidates(),
            "closed_nodes": sorted(public_pages.closed_nodes(state))}


@router.post("/admin/preview")
def admin_preview(req: _Selection):
    return public_pages.preview(req.app, req.modes, images=req.images)


@router.post("/admin/open")
def admin_open(req: _Open, request: Request):
    from api_vocabulary import human_authority
    human_authority(request)
    try:
        face = public_pages.open_page(req.app, req.modes, title=req.title, digest=req.digest,
                                      images=req.images, **req.model_dump(include=set(public_pages.DEFAULT_LIMITS)))
    except public_pages.Denied as e:
        return JSONResponse({"error": e.msg}, status_code=e.status)
    return {"page": _card(face)}


@router.post("/admin/close")
def admin_close(req: _Close, request: Request):
    from api_vocabulary import human_authority
    human_authority(request)
    return {"closed": public_pages.close_page(req.slug)}


@router.post("/admin/review")
def admin_review(req: _Close):
    try:
        return public_pages.review(req.slug)
    except public_pages.Denied as e:
        return _denied(e)


@router.post("/admin/reopen")
def admin_reopen(req: _Reopen, request: Request):
    from api_vocabulary import human_authority
    human_authority(request)
    try:
        result = public_pages.reopen(req.slug, req.digest)
        return {**result, "page": _card(result["page"])}
    except public_pages.Denied as e:
        return _denied(e)


@router.post("/admin/limits")
def admin_limits(req: _Settings, request: Request):
    from api_vocabulary import human_authority
    human_authority(request)
    try:
        return {"page": _card(public_pages.configure(**req.model_dump()))}
    except public_pages.Denied as e:
        return _denied(e)


@router.post("/admin/block")
def admin_block(req: _Block, request: Request):
    from api_vocabulary import human_authority
    human_authority(request)
    try:
        return {"page": _card(public_pages.configure(**req.model_dump()))}
    except public_pages.Denied as e:
        return _denied(e)
