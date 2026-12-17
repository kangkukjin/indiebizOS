"""USB로 연결한 폰과 이 PC의 주소록을 한 번 병합한다."""
import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    root = Path(os.environ.get("INDIEBIZ_CODE_ROOT") or Path(__file__).resolve().parents[2])
    sys.path.insert(0, str(root / "backend"))
import boot_paths  # noqa: E402,F401


def _phone_sync(bm) -> str:
    """폰↔맥 business.db 합집합 동기화 (맥 주도, adb USB 경유, 양방향 1회).
    폰 export→맥 머지 + 맥 export→폰 머지. 폰 앱 미기동 시 자동 기동 시도.
    자동응답=PC전용·내용=릴레이수렴이라 머지 대상은 주소록 메타데이터(이웃·연락처·사업·아이템·문서·지침)뿐."""
    import subprocess
    import time as _t
    import httpx as _hx
    from business_sync import export_business_db, merge_business_db
    PHONE_PKG = "com.indiebiz.phoneagent"
    PORT = 8799
    BASE = f"http://127.0.0.1:{PORT}"

    def _adb(*a, timeout=20):
        try:
            return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=timeout)
        except Exception:
            return None

    dev = _adb("devices")
    if dev is None:
        return json.dumps({"success": False, "error": "adb 실행 실패 — Android 플랫폼툴이 필요합니다."}, ensure_ascii=False)
    connected = [l for l in dev.stdout.splitlines()[1:] if l.strip() and l.strip().endswith("device")]
    if not connected:
        return json.dumps({"success": False, "error": "폰이 USB로 연결돼 있지 않습니다. 케이블을 연결한 뒤 다시 시도하세요."}, ensure_ascii=False)

    forwarding = _adb("forward", f"tcp:{PORT}", "tcp:8765")
    if forwarding is None or forwarding.returncode:
        return json.dumps({"success": False, "error": "폰 USB 포트 연결 실패. 한 대만 연결해 주세요."}, ensure_ascii=False)
    try:
        def _up():
            try:
                return _hx.get(f"{BASE}/launcher/instruments", timeout=3).status_code == 200
            except Exception:
                return False

        if not _up():
            # 폰 앱(백엔드) 미기동 → 자동 기동 후 대기
            _adb("shell", "am", "start", "-n", f"{PHONE_PKG}/.MainActivity")
            for _ in range(20):
                _t.sleep(1.5)
                if _up():
                    break
            if not _up():
                return json.dumps({"success": False, "error": "폰 앱 백엔드가 기동되지 않았습니다. 폰 잠금을 풀고 IndieBiz 앱을 한 번 열어주세요."}, ensure_ascii=False)

        # 폰 export → 맥 머지
        pe = _hx.get(f"{BASE}/business/sync/export", timeout=30).json()
        if not pe.get("success"):
            return json.dumps({"success": False, "error": f"폰 export 실패: {pe.get('error')}"}, ensure_ascii=False)
        from_phone = merge_business_db(bm, pe.get("data") or {})

        # 맥 export → 폰 머지
        me = export_business_db(bm)
        r = _hx.post(f"{BASE}/business/sync/merge", json={"data": me}, timeout=30).json()
        if not r.get("success"):
            return json.dumps({"success": False, "from_phone": from_phone,
                               "error": "PC 반영 후 폰 병합 실패: " + str(r.get("error") or "응답 확인 필요")},
                              ensure_ascii=False)
        to_phone = r.get("stats")

        def _s(stats, key):
            return sum(v.get(key, 0) for v in (stats or {}).values())
        msg = (f"폰 동기화 완료 — 맥이 폰에서 추가 {_s(from_phone,'added')}·갱신 {_s(from_phone,'updated')}건, "
               f"폰이 맥에서 추가 {_s(to_phone,'added')}·갱신 {_s(to_phone,'updated')}건.")
        return json.dumps({"success": True, "message": msg, "from_phone": from_phone, "to_phone": to_phone}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"success": False, "error": f"폰 동기화 오류: {e}"}, ensure_ascii=False)
    finally:
        _adb("forward", "--remove", f"tcp:{PORT}")


if __name__ == "__main__":
    from contextlib import redirect_stdout
    with redirect_stdout(sys.stderr):
        from business_manager import BusinessManager
        result = _phone_sync(BusinessManager())
    print(result)
