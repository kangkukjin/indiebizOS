"""저장된 신문 전용 접수증의 상태 조회. 새 발행은 등록 스크립트의 접수증을 쓴다."""
import json
from datetime import datetime
from pathlib import Path

from runtime_utils import get_base_path


def _outputs_dir():
    return get_base_path() / "projects" / "앱모드" / "outputs"


STATE_FILE = "newspaper_publish_state.json"   # 백그라운드 발행 진행 상태(뷰어·상태 버튼이 읽음)
STALE_BUILDING_SEC = 300                       # building 이 5분 넘게 남아 있으면 죽은 발행으로 간주


def task_status(ref: dict) -> dict:
    """③ 접수증 어댑터 — 상태 파일(한 발행만 기록) → 공통 투영. 다른 발행이 덮었으면 unknown."""
    import task_receipts as T
    st = _read_state(_outputs_dir())
    recorded = st.get("task_id") or st.get("started_at")
    if not st or recorded != ref["task_id"]:
        return T.view(ref, T.UNKNOWN, error="이 발행의 상태 기록이 없습니다(다른 발행이 덮었거나 기록 없음)")
    status = st.get("status")
    if status == "building":
        try:
            age = (datetime.now() - datetime.fromisoformat(st.get("started_at", ""))).total_seconds()
        except Exception:
            age = None
        if age is not None and age > STALE_BUILDING_SEC:
            return T.view(ref, T.INTERRUPTED, error=f"발행이 {int(age)}초째 building 으로 멈춤 — 발행 스레드가 사라진 것으로 판정", raw=st)
        return T.view(ref, T.RUNNING, progress={"started_at": st.get("started_at"), "age_sec": round(age) if age is not None else None}, raw=st)
    if status == "done":
        return T.view(ref, T.SUCCEEDED, result={"message": st.get("message", ""), "finished_at": st.get("finished_at")}, raw=st)
    if status == "error":
        return T.view(ref, T.FAILED, error=st.get("message") or "발행 실패", raw=st)
    return T.view(ref, T.UNKNOWN, error=f"알 수 없는 상태 '{status}'", raw=st)


def _read_state(out: Path) -> dict:
    try:
        return json.loads((out / STATE_FILE).read_text(encoding="utf-8"))
    except Exception:
        return {}
