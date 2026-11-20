"""070 발신 통화의 허브 경계. 소유자의, 지금 실행 중인 대화 턴에서 온 요청만 통화를 만든다.

등록 스크립트(전화걸기)가 허브에서 받은 대화 binding 을 그대로 되돌려 주면 실행 중인 그 턴과 대조한다.
요청 본문이 적어 보낸 DB 경로나 턴 ID 만으로는 발신하지 않는다.
"""
import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

import conversation_sessions as sessions
import outbound_call_requests as calls

router = APIRouter(prefix="/outbound-calls")


def _fail(code, message, status=400):
    return JSONResponse({"success": False, "error": {"code": code, "message": message}}, status_code=status)


def _origin(req):
    import principal
    if not principal.is_owner():
        return None, _fail("owner_only", "전화 발신은 소유자만 할 수 있습니다.", 403)
    origin = req.get("origin") if isinstance(req.get("origin"), dict) else {}
    binding = sessions.running_binding(origin.get("conversation") or {})
    if not binding:
        return None, _fail("no_running_turn", "실행 중인 대화 턴에서만 전화를 접수합니다.", 403)
    return binding, None


async def _run(function, *args):
    try:
        value = function(*args)
        if asyncio.iscoroutine(value):
            value = await value
        return {"success": True, "items": [value]}
    except calls.Refused as exc:
        return _fail("refused", str(exc))
    except (ValueError, TypeError) as exc:
        return _fail("invalid_request", str(exc))


@router.post("/check")
async def check():
    """걸지 않고 발신 준비를 본다: 회선 설정과 통화 판정. 워커와 같은 방식(띄운 작업)으로 판정을 돌린다."""
    import principal
    if not principal.is_owner():
        return _fail("owner_only", "전화 발신은 소유자만 할 수 있습니다.", 403)
    import outbound_call_worker as worker
    import outbound_sip as sip
    result = {"config": "ok", "judge": "ok"}
    try:
        sip.trunk()
    except ValueError as exc:
        result["config"] = str(exc)

    async def judge():
        # 실제 통화의 판정은 접수 요청이 끝난 뒤에 돈다. 같은 조건으로 본다.
        await asyncio.sleep(_CHECK_DELAY_S)
        try:
            await worker.preflight()
        except Exception as exc:
            result["judge"] = worker.why(exc)
        _checks[token] = result
    token = "check_" + __import__("uuid").uuid4().hex[:8]
    worker.spawn(judge(), token)
    return {"success": True, "items": [{"pending": token}]}


_checks = {}
_CHECK_DELAY_S = 1


@router.get("/check/{token}")
async def check_result(token: str):
    import principal
    if not principal.is_owner():
        return _fail("owner_only", "전화 발신은 소유자만 할 수 있습니다.", 403)
    if token not in _checks:
        return {"success": True, "items": [{"pending": token}]}
    return {"success": True, "items": [_checks.pop(token)]}


@router.post("")
async def create(req: dict):
    binding, error = _origin(req)
    return error or await _run(calls.request, binding, req.get("args") if isinstance(req.get("args"), dict) else {})


@router.post("/{call_id}/select")
async def select(call_id: str, req: dict):
    binding, error = _origin(req)
    args = req.get("args") if isinstance(req.get("args"), dict) else {}
    return error or await _run(calls.select, binding, call_id, args.get("option"), args.get("number"))


@router.post("/{call_id}/status")
async def status(call_id: str, req: dict):
    binding, error = _origin(req)
    return error or await _run(lambda: calls.receipt(calls.owned(binding, call_id), transcript=(req.get('args') or {}).get('transcript') is True))


@router.post("/{call_id}/cancel")
async def cancel(call_id: str, req: dict):
    binding, error = _origin(req)
    if error:
        return error
    try:
        calls.owned(binding, call_id)
    except calls.Refused as exc:
        return _fail("refused", str(exc))
    return await _run(calls.cancel, binding.db_path, call_id)
