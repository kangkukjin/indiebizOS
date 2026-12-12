"""회원 대화와 기록 조회의 공통 기기 신원 확인."""
import limb_keys


def _member_of(key: str):
    """회원 열쇠 → (rec, member_id, level) 또는 (None, 오류 봉투)."""
    rec = limb_keys.validate(key)
    if not rec:
        return None, {"success": False, "error": "invalid_or_expired_key"}
    if rec.get("member_id"):
        if not isinstance(rec.get("member_pc"), dict) or not rec.get("approved"):
            return None, {"success": False, "error": "device_not_approved"}
        return (rec, rec["member_id"], None), None
    nid = rec.get("neighbor_id")
    if nid in (None, ""):
        return None, {"success": False, "error": "not_member_key",
                      "message": "회원 PC 관리에서 발급한 등록 키가 필요합니다."}
    from body_trust import get_body_level, get_body_neighbor_id
    level = get_body_level(rec["device_id"])
    if level is None or str(get_body_neighbor_id(rec["device_id"])) != str(nid):
        return None, {"success": False, "error": "unlinked_device",
                      "message": "기기가 이웃 명부에 결합돼 있지 않습니다."}
    if not rec.get("approved"):
        return None, {"success": False, "error": "device_not_approved"}
    return (rec, str(nid), int(level)), None


def _principal_for(rec: dict, nid: str, level: int):
    import principal
    p = principal.member(nid, level, rec["device_id"])
    if not principal.authenticate(p, "m/chat"):
        return None
    return p
