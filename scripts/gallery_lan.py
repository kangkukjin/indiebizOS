"""Serve one existing public movie basket to selected home devices only.

Run with the path to a private JSON file (bind, port, clients, slug, fid).
The main API stays on loopback. Never mount the general application here.
"""
import asyncio
import hashlib
import ipaddress
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

import api_showcase as gallery
import hls_ladder
import thumbnails
from starlette.background import BackgroundTask
from public_face import _SPA_INDEX, _read_secret

STAGE = ROOT / "data/showcase_stage"
CACHE = STAGE / "lan_media"
LIMIT = 20 * 1024**3


def checked_path(folder, rel):
    base = Path(folder["path"]).resolve()
    target = (base / rel).resolve()
    if (not target.is_relative_to(base) or Path(rel).is_absolute()
            or any(part.startswith(".") for part in Path(rel).parts)):
        raise HTTPException(404)
    return target


def grouped(index):
    # Some sources have two keyframes a second. Keep exact contiguous byte
    # ranges, but request several GOPs together to avoid hundreds of seeks.
    segments = []
    for offset, size, duration in index["segments"]:
        if segments and segments[-1][2] < 5 and sum(segments[-1][:2]) == offset:
            start, length, seconds = segments[-1]
            segments[-1] = (start, length + size, seconds + duration)
        else:
            segments.append((offset, size, duration))
    return {**index, "segments": segments}


def prepare(source, dst, size):
    if not dst.exists():
        if size > LIMIT // 2 or shutil.disk_usage(STAGE).free < size + 3 * 1024**3:
            return None
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".build")
        # The existing gallery handles codec policy. Read it through the
        # restricted LAN route so ffmpeg never receives the origin secret.
        try:
            subprocess.run([
                "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                "-protocol_whitelist", "http,tcp", "-f", "mov", "-i", source,
                "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                "-movflags", hls_ladder._FRAG_SIDX_FLAGS, "-f", "mp4", str(tmp),
            ], check=True, timeout=600, stderr=subprocess.DEVNULL)
            if not hls_ladder.parse_sidx_file(str(tmp)):
                return None
            tmp.replace(dst)
            hls_ladder.prune_dir(str(CACHE), LIMIT)
        except (OSError, subprocess.SubprocessError):
            return None
        finally:
            tmp.unlink(missing_ok=True)
    return hls_ladder.parse_sidx_file(str(dst))


def cache_id(slug, fid, rel, tag):
    return hashlib.sha256(json.dumps([slug, fid, rel, tag]).encode()).hexdigest()[:32]


async def upstream(request, endpoint, params, probe=False):
    headers = {"X-Showcase-Secret": request.state.secret}
    if probe:
        headers["Range"] = "bytes=0-0"
    elif request.headers.get("range"):
        headers["Range"] = request.headers["range"]
    client = httpx.AsyncClient(trust_env=False, timeout=45)
    url = "http://127.0.0.1:8765/showcase/" + endpoint
    try:
        req = client.build_request("GET", url, params=params, headers=headers)
        response = await client.send(req, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(503) from None

    async def close():
        await response.aclose()
        await client.aclose()

    if response.status_code not in (200, 206):
        await close()
        raise HTTPException(response.status_code if response.status_code >= 400 else 502)
    if probe:
        await close()
        tag = response.headers.get("etag")
        size = response.headers.get("content-range", "").split("/")[-1]
        if not tag or response.status_code != 206 or not size.isdigit():
            raise HTTPException(404)
        return tag, int(size)
    allowed = ("content-length", "content-type", "accept-ranges", "content-range", "etag")
    return StreamingResponse(response.aiter_raw(), status_code=response.status_code,
                             headers={k: response.headers[k] for k in allowed if k in response.headers},
                             background=BackgroundTask(close))


def create_app(config):
    bind, port = config["bind"], config["port"]
    address = ipaddress.IPv4Address(bind)
    if not any(address in ipaddress.ip_network(cidr) for cidr in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Private bind address required")
    clients = set(config["clients"]) | {bind}
    slug, fid = config["slug"], config["fid"]
    prefix = "/s/" + slug
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    build_lock = asyncio.Lock()
    jobs = {}

    @app.middleware("http")
    async def gate(request: Request, call_next):
        if (not request.client or request.client.host not in clients
                or request.headers.get("host") != f"{bind}:{port}"
                or request.method != "GET"):
            return Response(status_code=403)
        state = gallery._load_state()
        basket = next((b for b in state.get("baskets", []) if b.get("slug") == slug), {})
        folder = gallery._folder(state, fid)
        secret = _read_secret()
        if (not secret or not folder or not folder.get("path")
                or state.get("settings", {}).get("access") != "public"
                or basket.get("all_folders") or basket.get("folder_ids") != [fid]):
            return Response(status_code=404)
        request.state.folder = folder
        request.state.secret = secret
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get(prefix + "/")
    def home():
        page = _SPA_INDEX.read_text(encoding="utf8")
        page = page.replace('<html lang="ko">', '<html lang="ko" data-home-gallery="1">')
        if (STAGE / "hls.min.js").is_file():
            page = page.replace("https://cdn.jsdelivr.net/npm/hls.js@1",
                                prefix + "/hls.min.js")
        return HTMLResponse(page)

    @app.get(prefix + "/hls.min.js")
    def library():
        return FileResponse(STAGE / "hls.min.js", media_type="application/javascript")

    @app.get(prefix + "/list")
    async def listing(request: Request, path: str = ""):
        if path:
            name, _, sub = path.partition("/")
            if name != fid:
                raise HTTPException(404)
            checked_path(request.state.folder, sub)
        return await upstream(request, "list/" + quote(slug, safe=""), {"path": path})

    async def build(source, dst, size):
        try:
            async with build_lock:
                return await run_in_threadpool(prepare, source, dst, size)
        finally:
            jobs.pop(dst, None)

    @app.get(prefix + "/{kind}/{name}")
    async def asset(request: Request, kind: str, name: str, rel: str,
                    q: str = "", t: float = 0, cls: str = "", shift: float = 0,
                    rev: str = ""):
        if name != fid or not rel or kind not in {"sub", "thumb", "media", "hls", "fragment"}:
            raise HTTPException(404)
        source = checked_path(request.state.folder, rel)
        suffix = "/" + quote(slug, safe="") + "/" + quote(fid, safe="")
        params = {"rel": rel}
        if kind == "sub":
            return await upstream(request, "subtitle" + suffix, dict(params, cls=cls, shift=shift))
        if kind == "thumb":
            return await upstream(request, "thumb" + suffix, params)
        media_kind = thumbnails.classify(str(source))
        if media_kind not in ("video", "audio", "photo"):
            raise HTTPException(404)
        if kind == "media":
            return await upstream(request, "media" + suffix, dict(params, t=t, q=q))
        if media_kind != "video":
            raise HTTPException(404)
        tag, size = await upstream(request, "media" + suffix, params, probe=True)
        key = cache_id(slug, fid, rel, tag)
        dst = CACHE / (key + ".mp4")
        if kind == "fragment":
            if rev != key or not dst.is_file():
                raise HTTPException(404)
            hls_ladder.touch(str(dst))
            return FileResponse(dst, media_type="video/mp4")
        if dst not in jobs:
            if len(jobs) >= 2:
                raise HTTPException(503)
            origin = f"http://{bind}:{port}{prefix}/media/{quote(fid, safe='')}"
            jobs[dst] = asyncio.create_task(build(origin + "?" + urlencode(params), dst, size))
        index = await asyncio.shield(jobs[dst])
        if not index:
            raise HTTPException(404)
        url = prefix + "/fragment/" + quote(fid, safe="") + "?" + urlencode(
            {"rel": rel, "rev": key})
        return Response(hls_ladder.variant_m3u8(grouped(index), url),
                        media_type="application/vnd.apple.mpegurl")

    return app


if __name__ == "__main__":
    settings = json.loads(Path(sys.argv[1]).read_text())
    uvicorn.run(create_app(settings), host=settings["bind"], port=settings["port"],
                proxy_headers=False, access_log=False)
