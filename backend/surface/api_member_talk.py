"""회원용 대화창(/m/talk) — 대화창 하나. 말로 하거나 글로 쓰고, 필요한 답은 회원 에이전트에게서 받는다.

- 등록: 브라우저가 기기 안에서 만든 서명 열쇠의 공개키로 요청하고, 주인이 회원 PC 관리에서 허락한다
  (비밀번호 없음 — member_web_enrollment). 허락 뒤의 모든 요청은 그 열쇠의 서명이 붙는다(MemberRoute).
- 권한: 주체는 회원(principal.member)이다. 턴은 기존 회원 러너가 돌리므로 회원에게 열린 낱말만 쓰이고,
  주인의 프로젝트·설정·기억·기기에는 라우트가 없다.
- 음성: 허브의 음성 설정·키로 연결만 열어 준다(키는 브라우저로 가지 않는다). 음성모델이 맡긴 요청은
  /m/talk/messages 로 들어와 회원 턴이 된다.
"""
import asyncio
import os
import re
import time
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

import api_member
from member_device_auth import MemberRoute, request_message

router = APIRouter(route_class=MemberRoute)

# 음성모델에 주는, 이 대화창에 대한 사실(주인 대화의 지시 뒤에 붙는다).
MEMBER_INSTRUCTIONS = (
    " 이 대화창은 회원용이고 여기서 사용자는 회원이다. 에이전트는 회원에게 허용된 도구로 질문에 답하고 작업을 수행한다. "
    "에이전트가 갖고 있는 기록은 이 회원의 것이다. 백엔드가 닿지 않는 것은 허브 주인의 기기·설정·파일·개인 자료다. "
    "회원 PC 작업 폴더에 관한 요청은 원문 그대로 에이전트에 맡긴다. "
    "회원이 여기나 내 주변의 장소를 찾으면 회원 기기의 현재 위치를 써서 찾도록 원래 요청을 에이전트에 맡긴다. "
    "잘못 알아들은 대상을 바로잡는 말은 이름만 다시 말해도 즉시 위임한다. "
    "도구가 중단 요청과 정정 접수를 확인해 준 뒤에만 바꿔서 진행한다고 말한다. "
    "후속 요청 저장이면 앞 작업은 그대로 진행 중이고 새 요청은 대기 중이라고 알린다. "
    "별개의 요청이나 추가 조건은 대기할 수 있다. 이미 실행된 동작이 취소됐다고 단정하지 않는다."
)
_ID = r"^[A-Za-z0-9_-]{1,80}$"

# 청탁 앱(ask-app) — 회원 PC에서 도는 AI 에이전트가 이 대화창의 계약(등록·서명·턴)을 그대로 쓰는 실행 파일이다.
# 자기를 User-Agent 로 밝히고, 허브는 그 등록에 표식(env.app)을 남겨 턴에 사실 한 줄을 붙인다.
ASK_APP_AGENT = "IndieBizAsk/"
ASK_APP_LABEL = "[AI 에이전트의 부탁] "
ASK_APP_FACT = ("\n\n[요청한 쪽] 이 회원의 PC에서 도는 AI 에이전트가 청탁 앱으로 보낸 요청이다. 답은 그 에이전트가 글로 읽고, "
                "이 턴이 회원 폴더에 놓은 파일은 턴이 끝나면 그 PC로 내려간다.")


class Keyed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=200)


def _member(key):
    """회원 열쇠 → (rec, member_id, level). 서명은 MemberRoute 가 이미 확인했다."""
    ident, error = api_member._member_of(key)
    if error:
        raise HTTPException(401, error.get("message") or "등록이 해제되었거나 만료되었습니다.")
    if not ident[0].get("web"):
        raise HTTPException(403, "이 브라우저에서 회원 등록을 요청해 주세요.")
    if api_member._principal_for(*ident) is None:
        raise HTTPException(403, "회원 신원을 확인하지 못했습니다.")
    return ident


def _trace(rec, text):
    """턴이 되기 전 구간(접속·음성 연결·분류·접수)의 흔적 — 허브 로그에서 '[회원대화]'로 찾는다."""
    print(f"[회원대화] {rec.get('alias') or rec.get('device_id')}({rec.get('device_id')}) {text}")


def _shown(text):
    """사람 화면에 내놓는 글 — 실행자에게만 붙인 '요청한 쪽' 사실은 걷고, 에이전트의 부탁임을 짧게 표시한다.
    한 PC 의 대화앱과 청탁 앱은 같은 회원이라, 에이전트가 맡긴 일도 대화앱의 지난 대화에 보인다."""
    text = str(text or "")
    return ASK_APP_LABEL + text.replace(ASK_APP_FACT, "") if ASK_APP_FACT in text else text


def _shown_title(title):
    """지난 대화의 제목(첫 질문을 한 줄로 펴서 80자로 자른 것)에서 같은 사실을 걷는다 — 잘려 끝만 남은 것까지.
    사실 문장은 언제나 글의 맨 끝에 붙으므로, 제목의 꼬리가 그 문장의 앞머리와 같으면 거기서 끊는다."""
    fact = " ".join(ASK_APP_FACT.split())
    at = next((i for i, ch in enumerate(title) if ch == fact[0] and len(title) - i > 1 and fact.startswith(title[i:])), -1)
    return title if at < 0 else ASK_APP_LABEL + title[:at].rstrip()


def _device_hint(agent: str) -> str:
    """주인이 요청을 알아보도록 User-Agent 에서 기기·브라우저 종류만 뽑는다."""
    system = next((label for mark, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                             ("Windows", "Windows"), ("Macintosh", "Mac"), ("Linux", "Linux"))
                   if mark in agent), "")
    browser = next((label for mark, label in ((ASK_APP_AGENT, "AI 에이전트 앱"), ("Edg/", "Edge"), ("SamsungBrowser", "Samsung Internet"),
                                              ("Whale", "Whale"), ("Firefox", "Firefox"), ("CriOS", "Chrome"),
                                              ("Chrome", "Chrome"), ("Safari", "Safari")) if mark in agent), "")
    return " · ".join(part for part in (system, browser) if part)


# ── 화면 ──

@router.get("/m/talk", response_class=HTMLResponse)
def talk_page():
    from member_talk_page import talk_html
    return HTMLResponse(talk_html(), headers={"Cache-Control": "no-store"})


# ── 홈 화면 설치 (웹 앱 매니페스트 + 서비스워커 + 아이콘) ──
# 대화창을 폰·태블릿·PC 에 앱으로 설치하게 하는 세트(원격런처 /launcher/ 의 것과 같은 원칙).
# 설치 판단은 등록보다 먼저 일어나므로 셋 다 공개 경로다 — 정적 자산이라 새는 정보가 없다.
_ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "talk")
_ICONS = ("icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png")


@router.get("/m/talk/manifest.webmanifest")
def talk_manifest():
    return JSONResponse({
        "id": "/m/talk",
        "name": "IndieBiz 대화",
        "short_name": "IB 대화",
        "description": "말이나 글로 묻고 답을 받는 대화창",
        "start_url": "/m/talk",
        "scope": "/m/talk",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#f7f8f2",
        "theme_color": "#f7f8f2",
        "lang": "ko",
        "icons": [
            {"src": "/m/talk/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/m/talk/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/m/talk/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
        ],
    }, media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@router.get("/m/talk/sw.js")
def talk_service_worker():
    """서비스워커 — 캐시하지 않는다. 대화창은 서버 시각과 등록 상태로 열리는 실시간 화면이라
    요청은 전부 네트워크로 흘려보낸다. 화면 주소(/m/talk)가 이 파일의 폴더 바깥이라 범위를 헤더로 넓힌다."""
    js = ("self.addEventListener('install', function(e){ self.skipWaiting(); });\n"
          "self.addEventListener('activate', function(e){ e.waitUntil(self.clients.claim()); });\n"
          "self.addEventListener('fetch', function(e){});\n")
    return Response(content=js, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/m/talk"})


def _icon(name):
    def talk_icon():
        return FileResponse(os.path.join(_ASSETS, name), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=604800"})
    return talk_icon


for _name in _ICONS:
    router.add_api_route("/m/talk/" + _name, _icon(_name), methods=["GET"], include_in_schema=False)


# ── 등록 (공개 경로 — 요청은 그 열쇠의 서명으로 스스로를 증명한다) ──

class Enroll(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(max_length=36)
    public_key: str = Field(max_length=100)
    name: str = Field(default="", max_length=40)
    # 누가 받아 줄 요청인가 — owner: 주인의 허락(새 회원), link: 이 PC 에서 먼저 등록된 앱(같은 회원에 잇기).
    kind: Literal["owner", "link"] = "owner"


async def _proved(req, request: Request):
    from member_web_enrollment import verify
    stamp = request.headers.get("x-member-time", "")
    nonce = request.headers.get("x-member-nonce", "")
    try:
        if abs(time.time() - int(stamp)) > 90 or not 16 <= len(nonce) <= 80:
            raise ValueError()
        verify(req.public_key, request.headers.get("x-member-signature", ""),
               request_message(request, await request.body(), stamp, nonce))
    except Exception as exc:
        raise HTTPException(401, "기기 증명을 확인하지 못했습니다. 기기의 시각이 맞는지 확인해 주세요.") from exc


@router.post("/m/talk/enroll")
async def enroll(req: Enroll, request: Request):
    import member_web_enrollment as enrollment
    await _proved(req, request)
    device = _device_hint(request.headers.get("user-agent", ""))
    try:
        result = await asyncio.to_thread(enrollment.request, req.request_id, req.public_key, req.name, device,
                                         req.kind)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    # 잇기 요청은 주인에게 가지 않는다 — 그 PC 에서 이미 허락받은 앱이 번호를 확인해 받는다.
    if result.pop("fresh") and req.kind == "owner":
        try:
            from notification_manager import get_notification_manager
            get_notification_manager().create(
                title="회원 기기 등록 요청", type="info", source="member",
                message=(f"'{' '.join(req.name.split())}' ({device or '기기 종류 모름'}) 이(가) 회원 대화창 등록을 "
                         f"요청했습니다. 확인 번호 {result['code']} — 회원 PC 관리에서 허락하거나 거절하세요."))
        except Exception:
            pass   # 알림 실패가 요청 접수를 되돌리지 않는다 — 요청은 관리 화면에 남아 있다
    return result


@router.post("/m/talk/enroll/status")
async def enroll_status(req: Enroll, request: Request):
    import member_web_enrollment as enrollment
    await _proved(req, request)
    return await asyncio.to_thread(enrollment.status, req.request_id, req.public_key)


class Link(Keyed):
    code: str = Field(pattern=r"^\d{6}$")
    confirm: bool = False


_LINK_MISSES = {}          # device_id → 틀린 잇기 번호를 낸 시각들 (남의 요청을 번호 맞히기로 끌어오지 못하게)
_LINK_MISS_LIMIT = 5


@router.post("/m/talk/link")
def link(req: Link):
    """이 PC 의 다른 앱 잇기 — 등록된 앱이 잇기 번호를 확인하고, 그 앱의 서명 열쇠를 자기 회원 자격에 더한다.
    주인의 허락은 이 PC 가 등록될 때 이미 받았다. confirm 없이 부르면 무엇을 잇는지만 보여 준다."""
    import member_web_enrollment as enrollment
    rec, _, _ = _member(req.key)
    now = time.time()
    misses = [at for at in _LINK_MISSES.get(rec["device_id"], []) if now - at < enrollment.LINK_TTL]
    if len(misses) >= _LINK_MISS_LIMIT:
        raise HTTPException(429, "잇기 번호를 여러 번 틀렸습니다. 15분 뒤에 다시 해 주세요.")
    try:
        if not req.confirm:
            found = enrollment.link_preview(req.code)
            if not found:
                raise ValueError("잇기 번호를 찾지 못했습니다. 15분이 지났으면 그 앱에서 다시 요청해 주세요")
            return found
        result = enrollment.link_approve(req.code, req.key)
    except ValueError as exc:
        _LINK_MISSES[rec["device_id"]] = misses + [now]
        raise HTTPException(404, str(exc)) from exc
    _trace(rec, f"앱 잇기 — '{result['name']}' ({result['device'] or '종류 모름'})")
    return {"name": result["name"], "device": result["device"]}


# ── 대화 ──

@router.post("/m/talk/hello")
def hello(req: Keyed, request: Request):
    import limb_keys
    from member_session import load_policy
    rec, _, _ = _member(req.key)
    agent = request.headers.get("user-agent", "")
    # 자리는 대화창 회원과 같다(허브의 회원 폴더 — env.client). 한 PC 의 대화앱과 청탁 앱은 같은 회원이므로
    # 어느 앱이 보낸 요청인지는 자격에 적지 않고 요청마다 본다(_attached).
    limb_keys.touch(req.key, host=_device_hint(agent), env={"client": "talk"})
    _trace(rec, "접속" + (" (청탁 앱)" if agent.startswith(ASK_APP_AGENT) else ""))
    return {"continuity": 1, "alias": rec.get("alias", ""), "notice": load_policy().get("notice", ""), "now": int(time.time())}


class Photo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base64: str = Field(min_length=1, max_length=8_000_000)
    media_type: Literal["image/jpeg", "image/png", "image/webp"] = "image/jpeg"


class ProgramAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    task_ref: dict[str, str]
    values: dict | None = None
    decline: bool = False
    resume_only: bool = False


_FOLDER = r"^[a-f0-9]{32}$"


class Message(Keyed):
    folder_id: str = Field(default="", pattern=_FOLDER)
    program_answer: ProgramAnswer | None = None
    memory: Literal["read", "write"] | None = None
    conversation: str = Field(pattern=_ID)
    message: str = Field(min_length=1, max_length=8000)
    request_id: str = Field(pattern=_ID)
    after_turn_id: str = Field(default="", max_length=80)
    replace_turn_id: str = Field(default="", max_length=80)
    images: list[Photo] = Field(default_factory=list, max_length=4)
    attachments: list[str] = Field(default_factory=list, max_length=10)   # /m/talk/upload 가 돌려준 회원 폴더 경로


def _quota():
    from member_session import load_policy
    return load_policy().get("home_quota_bytes")


def _attached(rec, member_id, req, created, from_agent=False):
    """사진·파일을 회원 폴더에 두고(사진도 — 나중에 다시 볼 수 있게) 에이전트에게 경로를 알린다.
    사진은 실행자가 read_attached_image 로 직접 본다(member_cli)."""
    import base64 as b64
    import member_home
    import hashlib
    if req.program_answer:
        import ibl_questions
        submitted = req.program_answer.model_dump()
        if (req.images or req.attachments or req.memory or req.after_turn_id or req.replace_turn_id
                or (submitted['decline'] or submitted['resume_only']) and submitted['values'] is not None):
            raise HTTPException(422, "프로그램 답변만 따로 보내세요.")
        try:
            ibl_questions.member_waiting(req.conversation, submitted=submitted)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"message": req.message, "program_answer": submitted, "count": 0, "files": []}
    lines, files = [], []
    for i, photo in enumerate(req.images):
        try:
            data = b64.b64decode(photo.base64, validate=True)
        except ValueError as exc:
            raise HTTPException(422, "사진을 읽지 못했습니다.") from exc
        ext = {"image/png": "png", "image/webp": "webp"}.get(photo.media_type, "jpg")
        saved = member_home.save_upload(member_id, f"photo-{time.strftime('%H%M%S')}-{i + 1}.{ext}", data, quota=_quota())
        if not saved.get("success"):
            raise HTTPException(409, saved.get("error") or "사진을 저장하지 못했습니다.")
        created.append(saved)
        files.append({"path": saved["path"], "sha256": saved["sha256"], "media_type": photo.media_type})
        lines.append(f"사진 {i + 1}: {saved['path']}")
    for raw in req.attachments:
        try:
            path = member_home.file_path(member_id, raw)
            files.append({"path": raw, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        except ValueError as exc:
            raise HTTPException(404, f"첨부 파일이 없습니다: {raw}") from exc
        lines.append(f"파일: {raw}")
    if lines:
        _trace(rec, "첨부 " + ", ".join(lines))
    note = ("\n\n[첨부 — 회원 폴더 안 경로]\n" + "\n".join(lines)) if lines else ""
    if from_agent:
        note += ASK_APP_FACT
    return {"message": req.message + note, "count": len(files), "files": files,
            "memory": req.memory if not files else None}


@router.post("/m/talk/messages")
def messages(req: Message, request: Request):
    import member_talk
    rec, member_id, level = _member(req.key)
    from_agent = request.headers.get("user-agent", "").startswith(ASK_APP_AGENT)
    from turn_followups import fingerprint
    excluded = {"key", "request_id", "after_turn_id"}
    if not req.folder_id:
        excluded.add("folder_id")
    if req.replace_turn_id:
        if (not re.fullmatch(_ID, req.replace_turn_id) or req.after_turn_id or req.images or req.attachments
                or req.memory or not req.request_id.startswith("voice-") or not req.message.strip()):
            raise HTTPException(422, "음성 정정 요청이 올바르지 않습니다.")
    else:
        excluded.add("replace_turn_id")
    if req.program_answer is None:
        excluded.add("program_answer")
    digest = fingerprint(req.model_dump(exclude=excluded))
    import member_receipts
    try:
        with member_receipts.preparing(member_id) as created:
            def prepare():
                payload = _attached(rec, member_id, req, created, from_agent)
                if req.folder_id:
                    payload["folder_id"] = req.folder_id
                return payload

            result = member_talk.submit(rec, member_id, level, req.conversation, req.request_id, digest,
                                        req.after_turn_id, prepare, req.replace_turn_id)
    except member_talk.Refused as exc:
        _trace(rec, f"요청 거절: {exc} — {req.message[:80]!r}")
        raise HTTPException(409, str(exc)) from exc
    _trace(rec, f"요청 접수 turn={result.get('turn_id', '-')} 상태={result['state']} 대화={req.conversation} — {req.message[:80]!r}")
    return result


class TurnRef(Keyed):
    folder_id: str = Field(default="", pattern=_FOLDER)
    wait: bool = False
    interim_count: int | None = Field(default=None, ge=0)
    restore: bool = False
    observe: bool = False
    pending_id: str = Field(default="", max_length=80)
    turn_id: str = Field(default="", max_length=80)
    conversation: str = Field(default="", max_length=80)


@router.post("/m/talk/state")
async def turn_state(req: TurnRef, request: Request):
    # 서명·기기·대화 확인은 기존 경로 그대로. 구독 후 조회하여 이미 도착한 명령도 놓치지 않는다.
    if not req.wait or req.restore or req.observe or not req.turn_id:
        return await asyncio.to_thread(_read_state, req)
    import member_player
    rec, _, _ = await asyncio.to_thread(_member, req.key)
    with member_player.listen(rec["device_id"], req.turn_id) as changed:
        result = await asyncio.to_thread(_read_state, req)
        if (result.get("state") == "running" and not (result.get("media") or result.get("location_request")
                                                       or result.get("folder_request"))
                and (req.interim_count is None or len(result.get("interim", [])) <= req.interim_count)):
            try:
                await asyncio.wait_for(changed.wait(), timeout=15)
            except asyncio.TimeoutError:
                pass
            if await request.is_disconnected():
                return Response(status_code=204)
            result = await asyncio.to_thread(_read_state, req)
        return {**result, "push": True}


def _read_state(req: TurnRef):
    import member_talk
    import member_player
    rec, _, _ = _member(req.key)
    result = member_talk.state(rec, req.turn_id, req.conversation, req.restore,
                               "" if req.restore or req.observe else req.folder_id)
    if result.get("question"):
        result["question"] = _shown(result["question"])
    import principal
    if (result.get("state") == "waiting_input" and result.get("conversation")
            and principal.current().kind == principal.KIND_MEMBER):
        from ibl_questions import member_waiting
        result["program_question"] = member_waiting(result["conversation"])
    if req.restore or req.observe:
        result.pop("location_request", None)
        return result
    # 턴이 맡긴 재생 명령 — 이 대화창이 페이지 안에서 틀고 /m/talk/media-result 로 알린다(member_player).
    if result.get("state") != "running" or not result.get("turn_id"):
        return result
    media = member_player.take(rec["device_id"], result["turn_id"])
    if media:
        _trace(rec, f"재생 명령 {media.get('action')} {media.get('name') or ''}")
        result["media"] = media
    return result


class FolderEntry(BaseModel):
    name: str = Field(max_length=255)
    kind: Literal["file", "directory"]


class FolderReply(BaseModel):
    success: bool
    error: str | None = Field(default=None, max_length=500)
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    content: str | None = Field(default=None, max_length=131072)
    hub_path: str | None = Field(default=None, max_length=400)
    entries: list[FolderEntry] | None = Field(default=None, max_length=100)
    next_offset: int | None = Field(default=None, ge=0)
    size: int | None = Field(default=None, ge=0)


class FolderConnection(Keyed):
    folder_id: str = Field(pattern=_FOLDER)


@router.post("/m/talk/folder-close")
def folder_close(req: FolderConnection):
    import member_talk
    rec, _, _ = _member(req.key)
    member_talk.disconnect_folder(rec, req.folder_id)
    return {"closed": True}


class FolderResult(FolderConnection):
    turn_id: str = Field(pattern=_ID)
    id: str = Field(pattern=_FOLDER)
    result: FolderReply | None = None  # 변경 직전 유효성 확인은 결과를 제출하지 않는다.


@router.post("/m/talk/folder-result")
def folder_result(req: FolderResult):
    import member_talk
    rec, _, _ = _member(req.key)
    result = req.result.model_dump(exclude_none=True) if req.result else None
    return {"accepted": member_talk.report_folder(rec, req.turn_id, req.folder_id, req.id, result)}


class BrowserPosition(BaseModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180, allow_inf_nan=False)
    accuracy_m: float = Field(ge=0, allow_inf_nan=False)


class LocationResult(Keyed):
    turn_id: str = Field(pattern=_ID)
    id: str = Field(pattern=_ID)
    position: BrowserPosition | None = None
    error: Literal["denied", "unavailable", "timeout", "unsupported"] | None = None


@router.post("/m/talk/location-result")
def location_result(req: LocationResult):
    import member_talk
    rec, _, _ = _member(req.key)
    if (req.position is None) == (req.error is None):
        raise HTTPException(422, "위치 또는 오류 중 하나를 보내세요.")
    if req.position is not None:
        result = {"success": True, "source": "browser", **req.position.model_dump()}
    else:
        reason = {"denied": "브라우저의 위치 권한이 꺼져 있습니다.", "timeout": "위치 측정 시간이 초과됐습니다.",
                  "unsupported": "브라우저가 위치 조회를 지원하지 않습니다.", "unavailable": "폰이 위치를 측정하지 못했습니다."}
        result = {"success": False, "error": reason[req.error] + " 검색할 기준 장소를 물어보세요."}
    return {"accepted": member_talk.report_location(rec["device_id"], req.turn_id, req.id, result)}


class MediaResult(Keyed):
    id: str = Field(min_length=1, max_length=80)
    success: bool
    playing: bool | None = None
    error: str = Field(default="", max_length=300)


@router.post("/m/talk/media-result")
def media_result(req: MediaResult):
    import member_player
    rec, _, _ = _member(req.key)
    accepted = member_player.report(rec["device_id"], req.id, {"success": req.success, "playing": req.playing,
                                                              "error": req.error})
    _trace(rec, f"재생 결과 {'성공' if req.success else '실패 ' + req.error[:80]}")
    return {"accepted": accepted}


@router.get("/m/talk/play/{token}")
async def play(token: str):
    """턴이 회원에게 준 열쇠로 그 곡 하나를 허브 중계로 듣는다. 열쇠가 곧 인증이다(member_player.grant)."""
    import member_player
    from api_ytrelay import relay_response
    video_id = member_player.granted(token)
    if not video_id:
        raise HTTPException(404, "재생 주소가 만료되었습니다. 다시 틀어 달라고 해 주세요.")
    return await relay_response(video_id, "audio", watch_log=False)


@router.post("/m/talk/cancel")
def turn_cancel(req: TurnRef):
    import member_talk
    rec, _, _ = _member(req.key)
    if req.pending_id:
        if req.turn_id or not req.conversation:
            raise HTTPException(422, "대기 요청을 하나만 지정해 주세요.")
        import member_receipts
        return member_receipts.cancel_pending(rec, req.conversation, req.pending_id)
    result = member_talk.cancel(rec, req.turn_id)
    _trace(rec, f"중단 요청 turn={req.turn_id} 받아들임={result['cancelled']}")
    return result


# ── 내 파일 (허브에 있는 이 회원의 폴더 — member_home) ──

class FileRef(Keyed):
    path: str = Field(min_length=1, max_length=400)


@router.post("/m/talk/files")
def my_files(req: Keyed):
    import member_home
    _, member_id, _ = _member(req.key)
    return member_home.listing(member_id)


@router.post("/m/talk/file")
def my_file(req: FileRef):
    import member_home
    rec, member_id, _ = _member(req.key)
    try:
        path = member_home.file_path(member_id, req.path)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    _trace(rec, f"파일 받기 {req.path!r} {path.stat().st_size}바이트")
    return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


class Upload(Keyed):
    request_id: str = Field(default="", pattern=_ID)
    name: str = Field(min_length=1, max_length=200)
    data: str = Field(min_length=1, max_length=30_000_000)   # base64 — 원본 20MB 남짓까지


@router.post("/m/talk/upload")
def upload(req: Upload):
    """대화에 붙일 파일 하나를 회원 폴더 uploads/ 에 올린다 → 회원 폴더 안 경로."""
    import base64 as b64
    import member_home
    rec, member_id, _ = _member(req.key)
    try:
        data = b64.b64decode(req.data, validate=True)
    except ValueError as exc:
        raise HTTPException(422, "파일 내용을 읽지 못했습니다.") from exc
    if req.request_id:
        import member_receipts
        try:
            saved = member_receipts.upload(rec, req.request_id, req.name, data, _quota())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    else:
        saved = member_home.save_upload(member_id, req.name, data, quota=_quota())
    if not saved.get("success"):
        raise HTTPException(409, saved.get("error") or "파일을 올리지 못했습니다.")
    _trace(rec, f"파일 올림 {saved['path']} {len(data)}바이트")
    return {"path": saved["path"], "bytes": len(data)}


# ── 지난 대화 (허브의 회원 폴더에 쌓인 질문과 답 — member_home) ──

class ConversationRef(Keyed):
    conversation: str = Field(pattern=_ID)


@router.post("/m/talk/history")
def history(req: Keyed):
    import member_home
    import member_receipts
    rec, member_id, _ = _member(req.key)
    result = member_home.conversations(member_id)
    for item in result["conversations"]:
        item["title"] = _shown_title(item["title"])
    active = member_receipts.active_chat(rec)
    if active and all(item["id"] != active["id"] for item in result["conversations"]):
        result["conversations"].insert(0, active)
    return result


@router.post("/m/talk/history/open")
def history_open(req: ConversationRef):
    import member_receipts
    rec, member_id, _ = _member(req.key)
    result = member_receipts.history(member_id, req.conversation)
    for turn in result["turns"]:
        turn["user"] = _shown(turn["user"])
    _trace(rec, f"지난 대화 열기 {req.conversation} 질문 {len(result['turns'])}개")
    return result


# ── 음성 ──

class Spoken(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=600)


class VoiceOpen(Keyed):
    conversation: str = Field(default="", max_length=80)
    sdp: str = Field(default="", max_length=65536)
    recent: list[Spoken] = Field(default_factory=list, max_length=4)


@router.post("/m/talk/voice-config")
def voice_config(req: Keyed, background_tasks: BackgroundTasks):
    """브라우저가 어느 전송(WebRTC·WebSocket)을 열지 먼저 묻는다. 키·모델은 내주지 않는다."""
    from launcher_chat_voice import connection_config
    _member(req.key)
    return connection_config(background_tasks)


@router.post("/m/talk/voice")
async def voice_open(req: VoiceOpen):
    """허브의 음성 설정으로 연결을 연다 — sdp 가 있으면 OpenAI 협상, 없으면 Gemini 임시 토큰."""
    from launcher_chat_voice import open_session
    rec, _, _ = _member(req.key)   # 주체를 이 요청의 문맥에 세운다
    if req.sdp and len(req.sdp) < 10:
        raise HTTPException(422, "SDP가 올바르지 않습니다.")
    began = time.monotonic()
    try:
        instructions = MEMBER_INSTRUCTIONS
        if req.conversation:
            import member_talk
            from chat_session_service import task_note
            current = await asyncio.to_thread(member_talk.state, rec, "", req.conversation)
            instructions += task_note(current)
        opened = await open_session([item.model_dump() for item in req.recent], instructions, req.sdp or None)
    except HTTPException as exc:
        _trace(rec, f"음성 연결 실패 {exc.status_code}: {exc.detail} ({time.monotonic() - began:.1f}초)")
        raise
    _trace(rec, f"음성 연결 {'WebRTC' if req.sdp else 'WebSocket'} ({time.monotonic() - began:.1f}초)")
    return opened


class Said(Keyed):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=700)


@router.post("/m/talk/voice-said")
def voice_said(req: Said):
    """음성으로 오간 말의 흔적 — 음성모델이 백엔드에 맡기지 않고 직접 답한 것도 허브 로그에서 찾게 한다."""
    rec, _, _ = _member(req.key)
    _trace(rec, f"음성 말 {'회원' if req.role == 'user' else '음성모델'} — {req.text!r}")
    return {"ok": True}


class Ready(Keyed):
    took: dict[str, int] = Field(max_length=8)


@router.post("/m/talk/voice-ready")
def voice_ready(req: Ready):
    """대화 시작을 누른 때부터 연결까지 화면이 잰 구간별 시간 — 어디서 기다렸는지 허브 로그에서 찾게 한다."""
    from launcher_chat_voice import ready_trace
    rec, _, _ = _member(req.key)
    _trace(rec, ready_trace(req.took))
    return {"ok": True}


class Intent(Keyed):
    voice_correction: bool = False
    conversation: str = Field(default="", pattern=_ID)
    utterance: str = Field(min_length=1, max_length=2400)
    context: str = Field(default="", max_length=2400)
    turn_id: str = Field(default="", max_length=80)


@router.post("/m/talk/voice-intent")
async def voice_intent(req: Intent):
    """음성모델이 맡긴 말만 분류한다(새 요청·진행 조회·취소…). 이 경로는 아무것도 실행하지 않는다."""
    import launcher_chat_voice
    import member_model_settings
    rec, _, _ = _member(req.key)   # 주체를 이 요청의 문맥에 세운다
    if req.turn_id and not re.fullmatch(_ID, req.turn_id):
        raise HTTPException(422, "턴 식별자가 올바르지 않습니다.")
    began = time.monotonic()
    try:
        options = {}
        if req.voice_correction and req.turn_id:
            import member_talk
            from voice_message import user_evidence
            # 화면 전사에는 다른 주제가 섞이거나 앞 질문이 잘릴 수 있다. 서명된 기기의
            # 지정 턴에서 이번 발화만 꺼낸다. 구버전 화면은 대화 번호 없이 턴을 지정한다.
            active = await asyncio.to_thread(member_talk.state, rec, req.turn_id, req.conversation, restore=True)
            if active["state"] == "running" and active.get("voice_request"):
                options["active_request"] = user_evidence(active["question"])[0].strip()
        with member_model_settings.scope():   # 회원 요청의 분류는 회원 모델 설정으로 한다
            decision = await launcher_chat_voice.classify(req.utterance, req.context, req.turn_id, **options)
    except HTTPException as exc:
        _trace(rec, f"음성 분류 실패 {exc.status_code}: {exc.detail} ({time.monotonic() - began:.1f}초) — {req.utterance[:80]!r}")
        raise
    _trace(rec, f"음성 분류 {decision['kind']} ({time.monotonic() - began:.1f}초, 진행 중 턴={req.turn_id or '-'}) — "
                f"말={req.utterance[:80]!r} 요청={decision['message'][:80]!r}")
    return decision


# ── 청탁 앱 (AI 에이전트용) — 안내와 내려받기 ──
# 회원 PC에서 도는 AI 에이전트(Claude Code 등)가 이 대화창의 계약을 그대로 쓰는 실행 파일(ask-app/).
# 안내 글과 실행 파일은 등록보다 먼저 읽히므로 공개 경로다 — 정적 자산이라 새는 정보가 없다.
_ASK_TARGETS = {"darwin-arm64": "mac-arm64", "darwin-x86_64": "mac-amd64", "darwin-amd64": "mac-amd64",
                "linux-x86_64": "linux-amd64", "linux-amd64": "linux-amd64",
                "linux-aarch64": "linux-arm64", "linux-arm64": "linux-arm64",
                "windows-amd64": "win-amd64.exe", "windows-x86_64": "win-amd64.exe"}


def _origin(request: Request) -> str:
    """이 요청이 들어온 공개 주소(터널 뒤에서는 넘겨받은 머리) — 안내 글의 명령에 그대로 적는다."""
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if scheme not in ("http", "https") or not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}(:\d{1,5})?", host):
        raise HTTPException(400, "접속 주소를 확인하지 못했습니다.")
    return f"{scheme}://{host}"


@router.get("/m/ask")
def ask_guide(request: Request):
    """청탁 앱 안내 — 사람도 AI 에이전트도 읽는 글 한 장(이 주소로 맞춘 설치 명령)."""
    origin = _origin(request)
    text = f"""# IndieBiz OS 청탁 앱 (indiebiz-ask)

이 PC에서 도는 AI 에이전트(Claude Code 등)가 {origin} 의 IndieBiz OS 에 일을 부탁하는 앱이다.
그림 그리기·사진 고치기, 자료 조사, 시세·날씨·장소 조회, 문서 읽기 같은 일을 그쪽 AI 가 자기 도구로 처리하고
답과 결과 파일을 이 PC로 돌려준다. 실행 파일 하나이고 따로 깔 것은 없다.

## 1. 받기

macOS · Linux:

    mkdir -p ~/.local/bin && curl -fsSL "{origin}/m/ask/app/$(uname -s | tr A-Z a-z)-$(uname -m)" -o ~/.local/bin/indiebiz-ask && chmod +x ~/.local/bin/indiebiz-ask

Windows (PowerShell):

    $d="$env:LOCALAPPDATA\\indiebiz-ask"; New-Item -ItemType Directory -Force $d | Out-Null; Invoke-WebRequest "{origin}/m/ask/app/windows-amd64" -OutFile "$d\\indiebiz-ask.exe"

## 2. 등록 (한 번)

회원은 PC 하나에 하나다. 이 PC에 IndieBiz 대화앱이 이미 등록되어 있으면 그 회원에 잇는다:

    ~/.local/bin/indiebiz-ask join {origin}

잇기 번호 여섯 자리가 나온다. 이 PC의 대화앱({origin}/m/talk)에서 '앱 잇기'를 눌러 그 번호를 넣으면
명령이 스스로 끝난다. 중앙 PC의 주인을 다시 거치지 않고, 대화앱과 같은 폴더·기억을 쓴다.

이 PC에 등록된 대화앱이 없으면 중앙 PC 주인의 허락을 받는다:

    ~/.local/bin/indiebiz-ask enroll {origin} --name "이 PC를 알아볼 이름"

확인 번호 네 자리가 나온다. 주인이 '회원 PC 관리 → 기기 등록 요청'에서 같은 번호를 보고 허락하면 명령이
스스로 끝난다. 나중에 이 PC에서 대화앱을 열면 '이 PC에 이미 등록된 앱이 있습니다'를 눌러 나온 번호를
`indiebiz-ask link <번호>` 로 받아 준다. 어느 쪽이든 비밀번호나 키를 옮겨 적는 일은 없다 — 이 설치가 만든
서명 열쇠가 신원이다.

## 3. AI 에이전트에 붙이기

Claude Code:

    claude mcp add --scope user indiebiz -- ~/.local/bin/indiebiz-ask mcp

그 밖의 MCP 클라이언트는 명령 `indiebiz-ask`, 인자 `mcp` 의 stdio 서버로 등록한다. 도구는 셋이다 —
`ask`(부탁), `result`(오래 걸린 부탁을 이어 받기), `cancel`(중단).
셸만 쓰는 에이전트는 `indiebiz-ask ask "부탁할 말" --file 붙일파일` 로 부른다(`indiebiz-ask help`).

## 알아 둘 것

- 부탁은 이 PC의 회원 자격으로 처리된다. 그쪽 주인의 설정·파일·기억에는 닿지 않는다.
- 이 PC의 회원은 한 번에 한 가지 일을 한다. 대화앱에서 맡긴 일이 도는 동안의 부탁은 그 일이 끝난 뒤 접수된다.
- 그쪽이 만든 파일은 턴이 끝나면 이 PC의 `indiebiz-files/` (또는 지정한 폴더)로 내려온다.
- 오래 걸리는 일은 '진행 중'으로 돌아온다. 같은 부탁을 다시 보내지 말고 `result` 로 이어 받는다.
"""
    return Response(content=text, media_type="text/markdown; charset=utf-8", headers={"Cache-Control": "no-store"})


@router.get("/m/ask/app/{target}")
def ask_app(target: str):
    from runtime_utils import get_base_path
    name = _ASK_TARGETS.get(target.lower())
    path = os.path.join(get_base_path(), "ask-app", "dist", "indiebiz-ask-" + name) if name else ""
    if not name or not os.path.isfile(path):
        raise HTTPException(404, "이 기기에 맞는 청탁 앱이 없습니다. 지원: macOS(arm64·x86_64), Linux(x86_64·arm64), Windows(amd64).")
    return FileResponse(path, media_type="application/octet-stream", filename="indiebiz-ask" + (".exe" if name.endswith(".exe") else ""),
                        headers={"Cache-Control": "no-cache"})
