"""Phone IBL execution and media routes; shares the authenticated app middleware."""
import asyncio
import json
import os
from pathlib import Path
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response


def _newspaper_hub_buttons():
    """기본 신문 앱이 허브에 맡긴 무입력 버튼의 판본과 원문."""
    from api_launcher_web import _load_standalone_instruments
    from runtime_utils import get_base_path

    path = get_base_path() / "data/instruments/newspaper.yaml"
    return {
        button["action"]: mode.get("edition", app["edition"])
        for _, app in _load_standalone_instruments([str(path)])
        for mode in app.get("modes", []) if mode.get("button_host") == "hub"
        for button in mode.get("buttons", []) if isinstance(button.get("action"), str)
    }


def _portal_templates():
    """동봉한 포털 관리 화면의 고정 호출만 허브로 보낸다. 원문은 입력과 분리한다."""
    import hashlib
    import re
    import yaml
    from runtime_utils import get_base_path

    path = get_base_path() / "data/instruments/portal.yaml"
    if not path.is_file():
        return {}
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != "addaccc0d00edfe32a6bab8ef7b77d3a59b1bb5d7fc23cf3f0122e02e7600511":
        return {}
    templates = {}

    def collect(value):
        if isinstance(value, dict):
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
        elif isinstance(value, str) and value.startswith('[self:script]{id:"포털관리",args:'):
            templates[value] = set(re.findall(r"\$(\w+)", value))

    collect(yaml.safe_load(raw))
    return templates


def install(app, get_scratch, _save_audio_to_phone, *, mac_post_json=None):
    portal_templates = _portal_templates() if mac_post_json else {}
    hub_buttons = _newspaper_hub_buttons() if mac_post_json else {}
    # Local library streams use the phone filesystem and the same source-path
    # checks/authentication as the desktop router. No hub proxy.
    from api_music import router as music_router
    app.include_router(music_router)

    # LAN 위임 토큰은 WebView 사용자를 대신해 답하거나 승인할 권한이 아니다.
    from api_ibl import list_questions, answer_ibl, approve_ibl

    def local_only(request: Request):
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "localhost"):
            raise HTTPException(403, "폰에서 직접 응답해 주세요.")

    for path, handler in (("questions", list_questions), ("answer", answer_ibl), ("approve", approve_ibl)):
        app.add_api_route("/ibl/" + path, handler, methods=["POST"], dependencies=[Depends(local_only)])

    @app.post("/launcher/phone-app-script/{script_id}")
    async def phone_app_script(script_id: str, args: dict, req: Request):
        if req.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse({"success": False, "error": "JSON 요청이 필요합니다."}, status_code=415)
        from indiebiz_app_scripts import run
        try:
            return await asyncio.to_thread(run, script_id, args)
        except Exception as exc:
            return JSONResponse({"success": False, "error": str(exc)}, status_code=400)

    @app.get("/ibl/capabilities")
    async def ibl_capabilities():
        from ibl_v2_entry import capabilities
        return capabilities()


    @app.post("/ibl/call")
    async def call_ibl_leaf(req: Request):
        from ibl_remote_call import receive
        payload = await req.json()
        return await asyncio.to_thread(receive, payload, get_scratch())


    @app.post("/ibl/execute")
    async def execute(req: Request):
        """정본 통합 실행기로 라우팅 — PC /ibl/execute 와 동일 계약.

        분산 라우팅은 엔진(ibl_engine.execute_ibl)이 액션 단위로 수행한다: 폰서 못 도는
        액션을 만나면 그 액션만 맥(연합 두뇌)에 위임(_forward_to_mac)하고 결과를 받아온다.
        합성 code(&/>>/??)의 각 leaf 가 chokepoint 를 거치므로 혼합 code 도 액션별로 쪼개져
        로컬/맥에서 따로 실행된다. 여기선 항상 로컬 엔진에 넘기면 됨(엔진이 알아서 라우팅)."""
        body = await req.json()
        code = body.get("code", "")
        if not code:
            return JSONResponse({"success": False, "error": "code 파라미터가 필요합니다."})

        # 포털 운영은 로컬 WebView의 정본 양식만 허용한다. 요청 경로·코드 조각은 위임하지 않는다.
        if (body.get("project_id") == "앱모드" and body.get("surface") == "web"
                and isinstance(code, str) and code in portal_templates):
            local_only(req)
            names = portal_templates[code]
            inputs = body.get("inputs", {})
            declared = body.get("declared_inputs", [])
            allowed = {"code", "edition", "project_id", "project_path", "surface", "inputs",
                       "declared_inputs", "check", "origin"}
            if (body.get("edition") != 2 or set(body) - allowed
                    or type(body.get("check", False)) is not bool
                    or not isinstance(inputs, dict) or set(inputs) - names
                    or not isinstance(declared, list) or any(not isinstance(k, str) or k not in names for k in declared)):
                return JSONResponse({"success": False, "error": "포털 앱 입력을 확인하세요."}, status_code=400)
            from thread_context import ISOLATED_ORIGINS
            payload = {"code": code, "edition": 2, "project_id": "앱모드", "surface": "web",
                       "inputs": inputs, "declared_inputs": declared, "check": body.get("check", False)}
            if isinstance(body.get("origin"), str) and body["origin"] in ISOLATED_ORIGINS:
                payload["origin"] = body["origin"]
            response = await mac_post_json("/ibl/execute", payload)
            if response is None:
                return JSONResponse({"success": False, "error": "포털을 관리하는 맥에 연결할 수 없습니다."},
                                    status_code=503)
            return Response(response.content, status_code=response.status_code, media_type="application/json")

        # 앱이 배포한 고정 버튼만 허브에 맡긴다. 입력·함수 정의·프로젝트 경로를 중계하지 않는다.
        if (body.get("project_id") == "앱모드" and body.get("surface") == "web"
                and isinstance(code, str) and code in hub_buttons):
            allowed = {"code", "edition", "project_id", "project_path", "surface", "inputs",
                       "declared_inputs", "check", "origin"}
            if (body.get("edition") != hub_buttons[code] or set(body) - allowed
                    or type(body.get("check", False)) is not bool
                    or body.get("inputs") or body.get("declared_inputs")):
                return JSONResponse({"success": False, "error": "신문 앱 버튼의 실행 계약과 다릅니다."}, status_code=400)
            from thread_context import ISOLATED_ORIGINS
            payload = {"code": code, "edition": hub_buttons[code], "project_id": "앱모드",
                       "surface": "web", "agent_id": "phone", "check": body.get("check") is True}
            if isinstance(body.get("origin"), str) and body["origin"] in ISOLATED_ORIGINS:
                payload["origin"] = body["origin"]
            response = await mac_post_json("/ibl/execute", payload)
            if response is None:
                return JSONResponse({"success": False, "error": "허브 응답을 확인하지 못했습니다. 발행 상태를 확인하세요."},
                                    status_code=503)
            return Response(response.content, status_code=response.status_code, media_type="application/json")

        # 빌림은 호출하는 주체가 액션 주체(설계결정 §6.4): 맥→폰 위임(forward_to_phone)이 호출자
        # 신원을 실어 보내면 그걸로 기록하고, 폰 자체 표면 호출(미동봉)이면 폰-자아("phone")로 떨어진다.
        agent_id = body.get("agent_id") or "phone"
        # 요청 표면('web' = 폰 WebView 런처) — 소리·저장이 어디서 나야 하는지의 판정 축(PC api_ibl 과 동일).
        # 2026-10-13: 손발 하달(limb_client)·폰 두뇌 호출은 surface 없음 → host(폰 스피커), WebView 는 client.
        surface = body.get("surface") or None

        # 무거운 import(system_tools→api_engine 등)는 첫 호출 시 지연 — 트리 + env 준비 후라 안전.
        from system_tools import _execute_ibl_unified

        def _run():
            request = {"code": code}
            for key in ("edition", "inputs", "declared_inputs", "function_refs", "check",
                        "resume", "reuse", "files", "files_from"):
                if key in body:
                    request[key] = body[key]
            from thread_context import (ISOLATED_ORIGINS, actor_context,
                                        set_current_surface, get_current_surface)
            origin = body.get("origin")
            if not isinstance(origin, str) or origin not in ISOLATED_ORIGINS:
                origin = None
            import approval_tokens
            from thread_context import (get_approval, set_approval, get_call_channel,
                                        set_call_channel, clear_call_channel)
            digest = approval_tokens.request_digest(code, body.get("inputs"), body.get("declared_inputs"),
                                                    body.get("function_refs"))
            previous_approval, previous_channel = get_approval(), get_call_channel()
            set_approval(body.get("approval"), digest)
            if surface == "web" and not body.get("agent_id"):
                set_call_channel("app", override=True)
            prev = get_current_surface()
            set_current_surface(surface)
            try:
                with actor_context(agent_id=agent_id, origin=origin):
                    return _execute_ibl_unified(request, get_scratch(), agent_id=agent_id)
            finally:
                set_approval(*previous_approval)
                if previous_channel is None:
                    clear_call_channel()
                else:
                    set_call_channel(previous_channel, override=True)
                set_current_surface(prev)   # to_thread 풀 스레드 재사용 — 반드시 복원

        # 엔진은 동기(내부에 자체 이벤트 루프 관리). 서버 asyncio 루프 블록 방지 위해 스레드로.
        result = await asyncio.to_thread(_run)

        obj = result
        if isinstance(obj, str):
            try:
                obj = json.loads(obj)
            except json.JSONDecodeError:
                return JSONResponse({"result": obj})
        # 분산 IBL: 맥서 위임받은 mp3(b64)를 폰 Music 폴더에 네이티브 저장(빌린 연산→로컬 산출물).
        # b64 는 WebView 로 안 보냄(Python↔Kotlin 으로만). 큰 파일도 JS 브리지 우회.
        if isinstance(obj, dict) and obj.get("download_in_client") and obj.get("b64"):
            obj = await asyncio.to_thread(_save_audio_to_phone, obj)
        return JSONResponse(obj)


    # === 조종실(수동) 폰-로컬 — 번역·검수·사전 (2026-07-22 표면 분리) ==================
    # 조종실은 폰네이티브 3탭의 핵심(사용자 확정). 리모컨 은퇴 후 catch-all 404 로 끊겨 있던
    # /ibl/translate·validate·actions/catalog 를 몸-로컬로 채운다.
    # 번역 = body_ask 컴파일러 재사용(사전-동봉 Gemini 경로 먼저, 없으면 조종실 번역기 —
    # 소유-필터로 자기 어휘만). 검수·사전 = 정본 api_ibl 로직 그대로(레지스트리=폰 번들 사전).


    @app.post("/ibl/translate")
    async def ibl_translate(payload: dict):
        intent = str((payload or {}).get("intent") or "").strip()
        if not intent:
            return JSONResponse({"detail": "빈 명령입니다."}, status_code=400)

        def _run():
            from body_ask import _compile
            return _compile(intent)

        r = await asyncio.to_thread(_run)
        if not (r.get("ok") and r.get("code")):
            return JSONResponse({"detail": r.get("error") or "번역 실패"}, status_code=503)
        return JSONResponse({"intent": intent, "ibl_code": r["code"],
                             "raw": r.get("raw") or r["code"]})


    @app.post("/ibl/validate")
    async def ibl_validate(payload: dict):
        # 정본 검수기 재사용 — 순수 함수(파싱+레지스트리 조회)라 직접 await. 빈 코드=400(HTTPException).
        import api_ibl

        class _Req:
            code = str((payload or {}).get("code") or "")
            edition = (payload or {}).get("edition")
            inputs = (payload or {}).get("inputs")

        return JSONResponse(await api_ibl.validate_ibl(_Req()))


    @app.get("/ibl/actions/catalog")
    async def ibl_catalog():
        # 조종실 'IBL 사전' 팔레트 — 폰 번들 레지스트리(자기 어휘만)가 그대로 카탈로그.
        import api_ibl
        return JSONResponse(await api_ibl.get_actions_catalog())


    # ============================================================================
    # 사진/미디어 서빙 — 폰 로컬 (몸-로컬 I/O, 맥 프록시 아님). ★catch-all 보다 먼저 등록.
    # [self:photo] 가 반환하는 records.image = "/photo/thumbnail?path=<폰 MediaStore 경로>" 를
    # 앱모드 image_grid 가 <img src> 로 부른다. 이 경로는 *폰 자신*의 파일(/storage/emulated/0/...)
    # 이라 catch-all 로 맥에 프록시하면 맥엔 그 경로가 없어 404 → 사진 뷰어가 통째로 깨졌다(원래 신고건).
    # 사진 뷰어는 몸-로컬: 폰이 자기 미디어를 직접 서빙한다(맥이 자기 미디어를 api_photo 로 서빙하듯,
    # file_index 가 Spotlight↔MediaStore 로 몸 분기하듯 — 패리티 기본·드리프트 0). 정본 api_photo 의
    # 함수(PIL 썸네일·EXIF 회전·FileResponse)를 그대로 위임한다. 폰 사진은 전부 JPEG(A36 검증)라 PIL OK.
    # 지연 import = serve() 의 _init_base 후 호출돼 sys.path/INDIEBIZ_BASE_PATH 준비됨.
    # ============================================================================
    @app.get("/photo/thumbnail")
    async def _photo_thumbnail(path: str, size: int = 200):
        from api_photo import get_thumbnail
        return await get_thumbnail(path=path, size=size)


    @app.get("/photo/video-thumbnail")
    async def _photo_video_thumbnail(path: str, size: int = 200):
        # 동영상 프레임 썸네일 — api_photo 는 ffmpeg 를 쓰지만 폰엔 ffmpeg 가 없다. Android 네이티브
        # ThumbnailUtils(OS 디코더, PhoneActions.videoThumbnail)로 프레임을 뽑아 JPEG 로 서빙한다.
        # 캐시는 api_photo 와 같은 THUMBNAIL_CACHE_DIR 공유(반복 그리드 로드 시 재디코딩 방지).
        # 네이티브 실패 시 정본 api_photo(ffmpeg) 폴백 — 폰엔 보통 미가용이나 맥/일관성 유지.
        import hashlib
        from fastapi.responses import FileResponse

        def _native():
            try:
                from api_photo import THUMBNAIL_CACHE_DIR
                os.makedirs(THUMBNAIL_CACHE_DIR, exist_ok=True)
                cache = os.path.join(
                    THUMBNAIL_CACHE_DIR,
                    hashlib.md5(f"pv:{path}:{size}".encode()).hexdigest() + ".jpg")
                if (os.path.exists(cache) and os.path.exists(path)
                        and os.path.getmtime(cache) >= os.path.getmtime(path)):
                    return cache
                from java import jclass  # Chaquopy — 폰 네이티브에만 존재
                PA = jclass("com.indiebiz.phoneagent.PhoneActions")
                raw = PA.videoThumbnail(path, int(size))
                data = bytes(raw) if raw else b""
                if not data:
                    return None
                with open(cache, "wb") as fh:
                    fh.write(data)
                return cache
            except Exception:
                return None

        cache = await asyncio.to_thread(_native)
        if cache:
            return FileResponse(cache, media_type="image/jpeg")
        from api_photo import get_video_thumbnail
        return await get_video_thumbnail(path=path, size=size)


    @app.get("/photo/image")
    async def _photo_image(path: str):
        # 원본 이미지(라이트박스·상세). FileResponse 라 실제 폰 경로면 그대로 서빙.
        from api_photo import get_image
        return await get_image(path=path)


    @app.get("/photo/video")
    async def _photo_video(path: str, request: Request):
        # 동영상 재생(Range 지원). FileResponse 라 실제 폰 경로면 그대로 서빙.
        from api_photo import get_video
        return await get_video(path=path, request=request)
