#!/usr/bin/env python3
"""사용자의 070 번호로 일반 전화를 걸어 용건을 전하고 답을 받아 온다 (docs/OUTBOUND_070_AI_ASSISTANT_DESIGN_2026_11_20.md).

[self:script]{op:"run", id:"전화걸기", args:{...}} — 허브의 /outbound-calls 를 호출한다. 통화는 허브가 하고 이 스크립트는 접수만 한다.
args:
  {"op":"call", "recipient":"김희정", "caller_name":"민수", "message":"오늘 저녁 늦는다", "questions":["들어갈 때 사 갈 것"],
   "followups":[{"description":"장보기 목록에 적기", "code":"<통화 뒤 실행할 IBL — $answer·$report·$answers·$recipient 를 쓴다>"}],
   "number":"<주소록에 없을 때만, 사용자가 이 대화에서 직접 말한 번호>", "order":1}
  {"op":"select", "call_id":"...", "option":0}        동명이인·복수 번호에서 사용자가 고른 선택지
  {"op":"select", "call_id":"...", "number":"010..."}  주소록에 번호가 없어 사용자가 말해 준 번호
  {"op":"status"|"cancel", "call_id":"..."}
  {"op":"check"}                                       걸지 않고 발신 준비 점검(회선 설정·통화 판정)
출력: items 한 행(접수증 — call_id·state·next). 실패는 success:false + error(code·message).
통화가 끝나면 허브가 결과를 원래 대화에 남긴다. 접수증만으로 통화 결과를 말하지 않는다.
"""
import json
import os
import sys
import urllib.error
import urllib.request

_PORT = os.environ.get("INDIEBIZ_API_PORT") or os.environ.get("INDIEBIZ_BACKEND_PORT") or "8765"
_BASE = f"http://127.0.0.1:{_PORT}"
_CALL_ARGS = ("recipient", "caller_name", "message", "questions", "followups", "number", "order")


def _http(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(_BASE + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return _norm(json.loads(resp.read().decode("utf-8") or "{}"), resp.status)
    except urllib.error.HTTPError as exc:
        try:
            return _norm(json.loads(exc.read().decode("utf-8") or "{}"), exc.code)
        except ValueError:
            return {"success": False, "error": {"code": f"http_{exc.code}", "message": str(exc)}}
    except (urllib.error.URLError, OSError) as exc:
        return {"success": False, "error": {"code": "backend_unreachable", "message": f"허브 백엔드에 닿지 못함: {exc}"}}


def _norm(body, status):
    if isinstance(body, dict) and "success" in body:
        return body
    detail = body.get("detail") if isinstance(body, dict) else body
    return {"success": False, "error": {"code": f"http_{status}",
                                        "message": "허브에 전화 발신 API 가 없습니다(백엔드 판 확인)" if status == 404 else str(detail)}}


def _origin():
    """허브가 이 스크립트를 띄울 때 준 대화 binding 을 그대로 되돌린다. 인자로는 받지 않는다 — 출처는 호출자가 적는 값이 아니다."""
    try:
        value = json.loads(os.environ.get("INDIEBIZ_CONVERSATION_BINDING") or "null")
    except ValueError:
        value = None
    return {"conversation": value} if isinstance(value, dict) else {}


def main():
    try:
        args = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    op, call_id = str(args.get("op") or "call"), urllib.request.quote(str(args.get("call_id") or ""), safe="")
    body = {"origin": _origin()}
    if op == "call":
        body["args"] = {k: args[k] for k in _CALL_ARGS if k in args}
        out = _http("/outbound-calls", body)
    elif op in ("select", "status", "cancel"):
        if not call_id:
            out = {"success": False, "error": {"code": "call_id_required", "message": "call_id 가 필요합니다"}}
        else:
            body["args"] = {k: args[k] for k in ("option", "number", "transcript") if k in args}
            out = _http(f"/outbound-calls/{call_id}/{op}", body)
    elif op == "check":
        out = _http("/outbound-calls/check", {})
        token = ((out.get("items") or [{}])[0] or {}).get("pending")
        for _ in range(40):   # 점검은 접수 요청이 끝난 뒤에 돈다 — 결과를 기다려 받는다
            if not token:
                break
            import time
            time.sleep(1)
            try:
                with urllib.request.urlopen(f"{_BASE}/outbound-calls/check/{token}", timeout=10) as resp:
                    out = json.loads(resp.read().decode("utf-8") or "{}")
            except (urllib.error.URLError, OSError, ValueError):
                continue
            token = ((out.get("items") or [{}])[0] or {}).get("pending")
    else:
        out = {"success": False, "error": {"code": "unknown_op", "message": "op 는 call·select·status·cancel·check 입니다"}}
    print(json.dumps({"success": bool(out.get("success")), "items": out.get("items") or [], "error": out.get("error")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
