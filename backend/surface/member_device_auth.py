"""설치에 묶인 회원 자격은 bearer 복사만으로 사용할 수 없다."""
import base64
import hashlib
import json
import threading
import time

from fastapi import HTTPException
from fastapi.routing import APIRoute
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import limb_keys

_lock = threading.Lock()
_nonces = {}


def request_message(request, body: bytes, stamp: str, nonce: str) -> bytes:
    """서명 대상 — 방법·경로(+질의)·본문 지문·시각·일회값."""
    return '\n'.join((request.method, request.url.path + ("?" + request.url.query if request.url.query else ""),
                      hashlib.sha256(body).hexdigest(), stamp, nonce)).encode()


class MemberRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            body = await request.body()
            key = request.headers.get('x-member-key', '')
            if not key and body:
                try:
                    value = json.loads(body)
                    key = value.get('key', '') if isinstance(value, dict) else ''
                except ValueError:
                    pass
            rec = limb_keys.validate(key) if isinstance(key, str) else None
            binding = (rec or {}).get('desktop')
            web = (rec or {}).get('web')
            if binding or web:
                stamp = request.headers.get('x-member-time', '')
                nonce = request.headers.get('x-member-nonce', '')
                message = request_message(request, body, stamp, nonce)
                signature = request.headers.get('x-member-signature', '')
                try:
                    if abs(time.time() - int(stamp)) > 90 or not 16 <= len(nonce) <= 80:
                        raise ValueError()
                    if binding:
                        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(binding['public_key'], validate=True))
                        public.verify(base64.b64decode(signature, validate=True), message)
                    else:
                        # 브라우저 기기 등록(member_web_enrollment) — 기기 안의 P-256 열쇠 서명.
                        # 한 PC 의 앱들(대화앱·청탁 앱)은 한 회원 자격에 묶인 서로 다른 열쇠로 서명한다.
                        from member_web_enrollment import verify_record
                        verify_record(rec, signature, message)
                    with _lock:
                        now = time.time()
                        for item, until in list(_nonces.items()):
                            if until < now:
                                del _nonces[item]
                        item = (rec['device_id'], nonce)
                        if item in _nonces or len(_nonces) >= 100000:
                            raise ValueError()
                        _nonces[item] = now + 180
                except Exception as exc:
                    raise HTTPException(401, '회원 PC 설치 증명이 필요합니다' if binding
                                        else '등록한 기기의 증명이 필요합니다') from exc
            return await original(request)
        return handler
