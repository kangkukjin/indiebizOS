"""브라우저 기기 등록 요청 — 비밀번호 없이, 기기가 만든 서명 열쇠와 중앙의 허락으로 등록한다.

브라우저는 하드웨어 일련번호를 읽지 못한다. 대신 기기 안에서 꺼낼 수 없는(non-extractable) P-256
서명 열쇠를 만들고 공개키만 보낸다. 주인이 요청을 허락하면 그 공개키에 묶인 회원 자격이 생기고,
이후 요청은 그 열쇠의 서명이 있어야 통한다(member_device_auth.MemberRoute). 원장은 limb_keys 한 벌.

한 PC 에 앱이 둘일 수 있다(회원 대화앱, AI 에이전트의 청탁 앱). 회원은 PC 이므로 둘은 같은 회원이다 —
나중에 온 앱은 주인에게 다시 묻지 않고, 그 PC 에서 먼저 등록된 앱이 잇기 번호를 확인해 자기 회원 자격에
그 앱의 서명 열쇠를 더한다(kind: link, 2026-12-24). 자격·폴더·기억·목록의 줄은 그대로 하나다.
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
LINK_TTL = 900               # 잇기 요청이 그 PC 의 등록된 앱을 기다리는 시간
MAX_KEYS = 6                 # 한 회원 자격에 묶이는 서명 열쇠(앱) 수


def public_keys(rec) -> list:
    """이 회원 자격으로 서명할 수 있는 열쇠들 — 등록 때의 것과, 그 뒤 이은 앱들의 것."""
    web = (rec or {}).get("web") or {}
    if not web.get("public_key"):
        return []
    return [web["public_key"], *(item["public_key"] for item in web.get("more", []))]


def verify_record(rec, signature: str, message: bytes) -> str:
    """이 자격의 열쇠 가운데 하나가 한 서명인가 → 그 공개키. 아니면 예외."""
    for key in public_keys(rec):
        try:
            verify(key, signature, message)
            return key
        except Exception:
            continue
    raise ValueError("등록한 기기의 서명이 아닙니다")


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
        life = KEEP if row.get("state") == "approved" else LINK_TTL if row.get("kind") == "link" else PENDING_TTL
        if now - row.get("created", 0) > life:
            del rows[rid]
    return rows


def _alive(rec):
    return bool(rec and not rec.get("revoked") and rec.get("web")
                and (rec.get("member_pc") or {}).get("enabled") is not False
                and not limb_keys._expired(rec))


def _record(data, row):
    return next((r for r in data["keys"].values() if r.get("device_id") == row.get("device_id")), None)


def request(request_id: str, public_key: str, name: str, device: str = "", kind: str = "owner") -> dict:
    """등록 요청을 남긴다. 같은 열쇠의 재요청은 같은 요청으로 돌아간다. 반환 = {state, code?, created}.

    kind 는 누가 받아 줄 요청인가 — owner(주인의 허락) 또는 link(그 PC 에서 먼저 등록된 앱). 한 열쇠의 요청은
    하나다: 다른 쪽으로 다시 요청하면 앞의 대기 요청은 거둔다."""
    if kind not in ("owner", "link"):
        raise ValueError("등록 요청을 확인할 수 없습니다")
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
            if row["state"] != "approved" and row.get("kind", "owner") != kind:
                del rows[rid]      # 받아 줄 쪽을 바꿨다
                continue
            return {"request_id": rid, "state": row["state"], "code": row["code"], "created": row["created"],
                    "fresh": False}
        if request_id in rows:
            raise ValueError("등록 요청을 확인할 수 없습니다")
        waiting = [row for row in rows.values() if row["state"] == "pending" and row.get("kind", "owner") == kind]
        if len(waiting) >= MAX_PENDING:
            raise ValueError("등록 요청이 밀려 있습니다. 관리자에게 알려 주세요" if kind == "owner"
                             else "잇기 요청이 밀려 있습니다. 잠시 뒤 다시 요청해 주세요")
        if kind == "link":
            # 잇기 번호는 그 PC 의 등록된 앱이 요청을 찾는 값이다 — 대기 중인 것끼리 겹치지 않게 뽑는다.
            taken = {row["code"] for row in waiting}
            code = next(c for c in iter(lambda: f"{secrets.randbelow(1000000):06d}", None) if c not in taken)
        else:
            code = f"{secrets.randbelow(10000):04d}"
        row = {"public_key": public_key, "name": name, "device": re.sub(r"[^\w .·()/-]", "", str(device))[:80],
               "code": code, "state": "pending", "created": time.time(), "kind": kind}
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
        if not _alive(rec) or public_key not in public_keys(rec):
            return {"state": "revoked"}
        return {"state": "approved", "key": rec["key"], "device_id": rec["device_id"], "alias": rec["alias"]}


def pending() -> list:
    with limb_keys._lock:
        rows = _rows(limb_keys._load())
        return sorted(({"id": rid, "name": row["name"], "device": row["device"], "code": row["code"],
                        "created": row["created"]} for rid, row in rows.items()
                       if row["state"] == "pending" and row.get("kind", "owner") == "owner"),
                      key=lambda item: item["created"])


def approve(request_id: str, name: str = "") -> dict:
    """주인의 허락 — 요청한 공개키에 묶인 회원 자격을 만든다."""
    with limb_keys._lock:
        data = limb_keys._load()
        row = _rows(data).get(request_id)
        if not row or row["state"] != "pending" or row.get("kind", "owner") != "owner":
            raise ValueError("대기 중인 등록 요청이 아닙니다")
        issued = limb_keys.mint(" ".join(str(name).split())[:100] or row["name"],
                                member_pc={"user_label": row["name"], "note": row["device"]},
                                web={"public_key": row["public_key"], "name": row["name"], "device": row["device"]})
        row.update(state="approved", device_id=issued["device_id"], created=time.time())
        limb_keys._save()
        return {"device_id": issued["device_id"], "alias": issued["alias"]}


def reject(request_id: str) -> bool:
    with limb_keys._lock:
        row = _rows(limb_keys._load()).get(request_id)
        if not row or row["state"] != "pending" or row.get("kind", "owner") != "owner":
            return False
        row.update(state="rejected", created=time.time())
        limb_keys._save()
        return True


def _link_row(rows, code: str):
    found = [(rid, row) for rid, row in rows.items()
             if row.get("kind") == "link" and row["state"] == "pending" and row["code"] == code]
    return found[0] if len(found) == 1 else (None, None)


def link_preview(code: str):
    """잇기 번호가 가리키는 요청 — 이어 주기 전에 무엇을 잇는지 보여 준다. 없으면 None."""
    with limb_keys._lock:
        _, row = _link_row(_rows(limb_keys._load()), str(code))
        return {"name": row["name"], "device": row["device"]} if row else None


def link_approve(code: str, key: str) -> dict:
    """등록된 앱의 승인 — 요청한 앱의 서명 열쇠를 승인한 쪽의 회원 자격에 더한다(새 회원을 만들지 않는다)."""
    with limb_keys._lock:
        data = limb_keys._load()
        rid, row = _link_row(_rows(data), str(code))
        if not row:
            raise ValueError("잇기 번호를 찾지 못했습니다. 15분이 지났으면 그 앱에서 다시 요청해 주세요")
        rec = data["keys"].get(key)
        if not _alive(rec):
            raise ValueError("이 기기의 등록을 확인하지 못했습니다")
        keys = public_keys(rec)
        if row["public_key"] not in keys:
            if len(keys) >= MAX_KEYS:
                raise ValueError("이 회원에 이은 앱이 이미 많습니다. 관리자에게 정리를 부탁해 주세요")
            rec["web"].setdefault("more", []).append({"public_key": row["public_key"], "name": row["name"],
                                                     "device": row["device"], "added": time.time()})
        row.update(state="approved", device_id=rec["device_id"], created=time.time())
        limb_keys._save()
        return {"name": row["name"], "device": row["device"], "device_id": rec["device_id"], "alias": rec["alias"]}
