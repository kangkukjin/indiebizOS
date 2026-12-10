"""브라우저 기기 등록 요청 — 비밀번호 없이, 기기가 만든 서명 열쇠와 중앙의 허락으로 등록한다.

브라우저는 하드웨어 일련번호를 읽지 못한다. 대신 기기 안에서 꺼낼 수 없는(non-extractable) P-256
서명 열쇠를 만들고 공개키만 보낸다. 주인이 요청을 허락하면 그 공개키에 묶인 회원 자격이 생기고,
이후 요청은 그 열쇠의 서명이 있어야 통한다(member_device_auth.MemberRoute). 원장은 limb_keys 한 벌.
"""
import base64
import re
import secrets
import time
import uuid

import limb_keys
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

PENDING_TTL = 86400          # 허락을 기다리는 요청·거절 기록의 수명
KEEP = 7 * 86400             # 허락된 요청 기록(열쇠 재수령용)의 수명
MAX_PENDING = 30             # 공개 경로이므로 대기 요청 수에 상한을 둔다


def verify(public_key: str, signature: str, message: bytes) -> None:
    """P-256 공개키(압축하지 않은 점, base64)와 r||s 서명(base64). 틀리면 예외."""
    raw = base64.b64decode(public_key, validate=True)
    sig = base64.b64decode(signature, validate=True)
    if len(raw) != 65 or len(sig) != 64:
        raise ValueError("서명 형식 오류")
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    public.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")),
                  message, ec.ECDSA(hashes.SHA256()))


def _rows(data):
    rows = data.setdefault("web_requests", {})
    now = time.time()
    for rid, row in list(rows.items()):
        if now - row.get("created", 0) > (KEEP if row.get("state") == "approved" else PENDING_TTL):
            del rows[rid]
    return rows


def _alive(rec):
    return bool(rec and not rec.get("revoked") and rec.get("web")
                and (rec.get("member_pc") or {}).get("enabled") is not False
                and not limb_keys._expired(rec))


def _record(data, row):
    return next((r for r in data["keys"].values() if r.get("device_id") == row.get("device_id")), None)


def request(request_id: str, public_key: str, name: str, device: str = "") -> dict:
    """등록 요청을 남긴다. 같은 열쇠의 재요청은 같은 요청으로 돌아간다. 반환 = {state, code?, created}."""
    name = " ".join(str(name).split())
    if not 1 <= len(name) <= 40:
        raise ValueError("이름을 입력해 주세요")
    try:
        uuid.UUID(request_id)
        if len(base64.b64decode(public_key, validate=True)) != 65:
            raise ValueError
    except Exception as exc:
        raise ValueError("등록 요청을 확인할 수 없습니다") from exc
    with limb_keys._lock:
        data = limb_keys._load()
        rows = _rows(data)
        for rid, row in list(rows.items()):
            if row["public_key"] != public_key:
                continue
            if row["state"] == "approved" and not _alive(_record(data, row)):
                del rows[rid]      # 해제된 기기는 새로 허락을 받는다
                continue
            return {"request_id": rid, "state": row["state"], "code": row["code"], "created": row["created"],
                    "fresh": False}
        if request_id in rows:
            raise ValueError("등록 요청을 확인할 수 없습니다")
        if sum(1 for row in rows.values() if row["state"] == "pending") >= MAX_PENDING:
            raise ValueError("등록 요청이 밀려 있습니다. 관리자에게 알려 주세요")
        row = {"public_key": public_key, "name": name, "device": re.sub(r"[^\w .·()/-]", "", str(device))[:80],
               "code": f"{secrets.randbelow(10000):04d}", "state": "pending", "created": time.time()}
        rows[request_id] = row
        limb_keys._save()
        return {"request_id": request_id, "state": "pending", "code": row["code"], "created": row["created"],
                "fresh": True}


def status(request_id: str, public_key: str) -> dict:
    """요청한 기기가 자기 요청의 처리 결과를 본다. 허락됐으면 회원 열쇠를 건넨다(호출자가 서명을 확인한 뒤)."""
    with limb_keys._lock:
        data = limb_keys._load()
        row = _rows(data).get(request_id)
        if not row or row["public_key"] != public_key:
            return {"state": "unknown"}
        if row["state"] != "approved":
            return {"state": row["state"], "code": row["code"]}
        rec = _record(data, row)
        if not _alive(rec) or rec["web"]["public_key"] != public_key:
            return {"state": "revoked"}
        return {"state": "approved", "key": rec["key"], "device_id": rec["device_id"], "alias": rec["alias"]}


def pending() -> list:
    with limb_keys._lock:
        rows = _rows(limb_keys._load())
        return sorted(({"id": rid, "name": row["name"], "device": row["device"], "code": row["code"],
                        "created": row["created"]} for rid, row in rows.items() if row["state"] == "pending"),
                      key=lambda item: item["created"])


def approve(request_id: str, name: str = "") -> dict:
    """주인의 허락 — 요청한 공개키에 묶인 회원 자격을 만든다."""
    with limb_keys._lock:
        data = limb_keys._load()
        row = _rows(data).get(request_id)
        if not row or row["state"] != "pending":
            raise ValueError("대기 중인 등록 요청이 아닙니다")
        issued = limb_keys.mint(" ".join(str(name).split())[:100] or row["name"],
                                member_pc={"user_label": row["name"], "note": row["device"]},
                                web={"public_key": row["public_key"]})
        row.update(state="approved", device_id=issued["device_id"], created=time.time())
        limb_keys._save()
        return {"device_id": issued["device_id"], "alias": issued["alias"]}


def reject(request_id: str) -> bool:
    with limb_keys._lock:
        row = _rows(limb_keys._load()).get(request_id)
        if not row or row["state"] != "pending":
            return False
        row.update(state="rejected", created=time.time())
        limb_keys._save()
        return True
