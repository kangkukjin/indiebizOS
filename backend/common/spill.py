"""spill.py — 파이프 통화의 스필(외부화)과 참조 해소 (2026-08-22, 프로그램급 IBL M5 / 설계 §2.5-3·2.6).

크기는 문장이 모르는 런타임 사실이라 엔진만 안다. 통화가 임계를 넘으면 엔진이 파일로 내리고
파이프에는 **참조**만 흘린다 — 그리고 **신고**한다(침묵 클램프 금지).

참조 봉투 모양(= `[self:write]{spill:true}` 와 같은 규약):
    {"items": [], "ref": {"path", "kind", "count", "bytes", "expires_at"}, "_spilled": true}

소비자(변환자 `_get_items`·each 입력·$items 바인딩·write 싱크)는 `resolve_ref` 한 줄로 투명하게
읽는다. 디렉토리 `data/spill/` 은 소유 선언상 **cache** 계급 — 문장을 다시 돌리면 재생산되는
파생물이라 기계 삭제가 맞다(2026-08-22 판정): 쓸 때마다 24h 지난 파일을 기회주의적으로 거둔다.
"""
import json
import contextvars

_spill_root = contextvars.ContextVar("spill_root", default=None)

import os
import threading
import time
import uuid
from typing import Any, Dict, Optional, Tuple

SPILL_TTL_S = 24 * 3600
# 하위 트리(tool_evidence/<네임스페이스>·supervision/<턴>)의 증거·감독 기록 보존(2026-10-04 사용자 판정 7일).
# result_ref 회수는 최근 턴에만 유효하므로 그 뒤는 역사일 뿐 — 전에는 gc 가 최상위 파일만 봐 무한히 쌓였다(7.4GB).
# 7일을 넘겨 남길 파일은 부르는 쪽이 gc_evidence(keep=...) 로 건넨다. 무엇이 남을지는 여기서 정하지 않는다
# (2026-11-27 사용자 판정: 문제공간차트는 남긴다 — 목록은 episode_recall.path_record_keep).
EVIDENCE_TTL_S = 7 * 24 * 3600
# 통신 한도와 실행 수명은 독립적이다. 기본 완료 대기에는 총시간 마감이 없다.
# SURFACE_CLIENT_WALL_S는 기존 설정 소비자의 호환 이름이다.
from common.completion_contract import MCP_CLIENT_TIMEOUT_S as SURFACE_CLIENT_WALL_S
SURFACE_WALL_MARGIN_S = 60
TICKET_MAX_WAIT_S = 840  # 명시적 recover 한 번의 조회 상한; 작업 수명 아님
TICKET_POLL_S = 2.0
AUTO_SPILL_THRESHOLD = 200_000          # 문자 — 이 위는 모델 컨텍스트로 돌려 보낼 크기가 아니다
# 표시 예산이 있는 문서(기본 본문 60K + JSON 구조)의 MCP 전달 여유.
# CLI 생성자와 MCP 경계가 같은 값을 쓴다. 명시한 사용자 환경값은 우선한다.
DISPLAY_MCP_OUTPUT_TOKENS = 125_000     # MCP 경계의 1.6자/토큰 환산으로 200K자
# 봉투 **표시 사본**의 가지당 상한 — providers 절단(액션당 MAX_TOOL_RESULT_LENGTH=16,000,
# 3벌 동일)과 동율. 병렬 가지 원형이 이 위면 표시 사본을 스필 참조+preview 로 바꾼다
# (2026-08-29: 구조-무지 머리·꼬리 절단이 첫 큰 가지 뒤의 가지를 통째로 증발시키던 자리).
ENVELOPE_KEEP_MAX = 16_000


def _root() -> str:
    """스필 루트 시임(2026-10-04). 순수 코어(ibl_envelope → 여기)라 runtime_utils 를 import 할 수
    없다(층 관문) — 실행자가 준 데이터 루트 환경 계약을 사용한다. 스필 소비자는 이 시임(spill_dir) 을 쓰고 직접
    `get_base_path()/data/spill` 을 짓지 말 것. 시험은 conftest 가 `_root` 를 tmp_path 로 바꾼다."""
    if _spill_root.get() is not None:
        return _spill_root.get()
    state = os.environ.get("INDIEBIZ_RUNTIME_STATE_DIR")
    if state:
        return os.path.join(state, "spill")
    base = os.environ.get("INDIEBIZ_BASE_PATH")
    if base:
        return os.path.join(base, "data", "spill")
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(here, "data", "spill")


def spill_dir() -> str:
    d = _root()
    os.makedirs(d, exist_ok=True)
    return d


def gc(max_age_s: int = SPILL_TTL_S) -> int:
    """TTL 지난 **최상위** 스필 파일 삭제 — 삭제 수 반환. 실패는 조용히(캐시 청소가 본 작업을 깨면 안 된다).
    티켓마다 async 경로(ticket_begin)에서 불리므로 싸야 한다 — 하위 트리는 걷지 않는다(gc_evidence)."""
    n = 0
    try:
        d = _root()
        if not os.path.isdir(d):
            return 0
        now = time.time()
        for name in os.listdir(d):
            p = os.path.join(d, name)
            try:
                if os.path.isfile(p) and now - os.path.getmtime(p) > max_age_s:
                    if name.startswith('ticket_'):
                        from common.completion_contract import owner_alive
                        try:
                            with open(p, encoding='utf-8') as f:
                                rec = json.load(f)
                            if rec.get('status') == 'running' and owner_alive(rec.get('owner')) is True:
                                continue
                        except (OSError, ValueError):
                            continue
                    os.remove(p)
                    n += 1
            except OSError:
                pass
    except Exception:
        pass
    return n


def gc_evidence(max_age_s: int = EVIDENCE_TTL_S, keep=()) -> int:
    """하위 트리(tool_evidence/<네임스페이스>·supervision/<턴> 등)의 TTL(7일) 지난 파일 삭제, 빈 디렉터리 제거.
    디스크를 재귀 순회하므로 async 경로에서 부르지 말 것 — 호출 = 일일 유지보수 번들(world_pulse_health).
    2026-10-04 전에는 아무도 하위 트리를 걷지 않아 7.4GB·2.3GB 가 무한 누적됐다.

    keep = 나이와 무관하게 남길 파일의 실제 경로(os.path.realpath) 모음. 그 파일이 든 디렉터리도 남는다."""
    n = 0
    try:
        d = _root()
        if not os.path.isdir(d):
            return 0
        now = time.time()
        keep = frozenset(keep)
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if os.path.isdir(p):
                n += _gc_tree(p, now, max_age_s, keep)
    except Exception:
        pass
    return n


def _gc_tree(top: str, now: float, max_age_s: int, keep=frozenset()) -> int:
    """하위 트리: TTL 지난 파일 삭제 → 빈 디렉터리 제거(아래부터). 실패는 조용히."""
    n = 0
    for root, dirs, files in os.walk(top, topdown=False):
        real = os.path.realpath(root) if keep else root
        for f in files:
            p = os.path.join(root, f)
            try:
                if keep and os.path.join(real, f) in keep:
                    continue
                if now - os.path.getmtime(p) > max_age_s:
                    os.remove(p)
                    n += 1
            except OSError:
                pass
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except OSError:
            pass
    return n


def make_ref(path: str, kind: str, count: Optional[int], nbytes: int) -> Dict[str, Any]:
    return {"path": path, "kind": kind, "count": count, "bytes": nbytes,
            "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + SPILL_TTL_S))}


def spill_write(payload: str, tag: str = "step") -> Dict[str, Any]:
    """통화(문자열)를 스필 파일로 내리고 참조 봉투(dict)를 돌려준다."""
    gc()
    d = spill_dir()
    kind, count = "text", None
    s = payload.lstrip()
    if s[:1] in "{[":
        try:
            obj = json.loads(payload)
            if isinstance(obj, dict) and isinstance(obj.get("items"), list):
                kind, count = "items", len(obj["items"])
            elif isinstance(obj, list):
                kind, count = "list", len(obj)
            else:
                kind = "json"
        except Exception:
            pass
    # 이름의 확장자는 내용을 따른다. 글을 .json 으로 내리면 [self:read]{path} 가 JSON 으로 풀다 실패해
    # 넘친 결과를 IBL 로 다시 읽을 수 없다(2026-12-23, 넘친 model_result 30개 중 28개가 글이었다).
    ext = "txt" if kind == "text" else "json"
    name = f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}_{uuid.uuid4().hex[:6]}.{ext}"
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(payload)
    return {"items": [], "ref": make_ref(path, kind, count, len(payload)), "_spilled": True}


def is_ref(obj: Any) -> bool:
    return (isinstance(obj, dict) and isinstance(obj.get("ref"), dict)
            and isinstance(obj["ref"].get("path"), str)
            and (obj.get("_spilled") or obj.get("spilled")))


def read_ref(ref: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(본문, 오류문). 만료·부재는 정직한 오류."""
    path = ref.get("path")
    if _spill_root.get() is not None and path:
        # 회원 턴에서 전달된 참조로 주인의 파일을 읽지 않는다. symlink도 정규화한다.
        root = os.path.realpath(_spill_root.get())
        try:
            if os.path.commonpath([root, os.path.realpath(path)]) != root:
                return None, "현재 작업 밖의 스필 참조입니다"
        except (ValueError, TypeError):
            return None, "올바르지 않은 스필 참조입니다"
    if not path or not os.path.isfile(path):
        return None, (f"스필 참조가 가리키는 파일이 없습니다: {path} — 스필은 {SPILL_TTL_S // 3600}h 뒤 "
                      "삭제됩니다(캐시). 문장을 다시 실행하세요.")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(), None
    except OSError as e:
        return None, f"스필 참조 읽기 실패: {e}"


def resolve_ref(obj: Any) -> Tuple[Any, Optional[str]]:
    """참조 봉투면 본문을 복원한다. 혼합 봉투의 생산자 메타는 보존한다.

    순수 스필 봉투(items/ref/_spilled)면 예전처럼 저장 본문 자체를 돌려준다.
    생산자가 file_path·preview 같은 형제 메타와 items 참조를 함께 냈다면,
    참조가 대표하는 items 만 복원하고 형제 메타는 잃지 않는다. 파이프 주입부가
    혼합 봉투를 통째로 참조로 오인해 본문 위치를 버리면 소비자가 계약을 잘못
    판정하므로, 참조를 해소하는 이 한 관문에서 봉투를 다시 합친다.
    """
    if not is_ref(obj):
        return obj, None
    body, err = read_ref(obj["ref"])
    if err:
        return obj, err
    resolved = body
    s = body.lstrip()
    if s[:1] in "{[":
        try:
            resolved = json.loads(body)
        except Exception:
            pass

    ref_keys = {"items", "ref", "_spilled", "spilled"}
    if set(obj) - ref_keys:
        merged = {k: v for k, v in obj.items() if k not in ref_keys}
        if isinstance(resolved, dict):
            merged.update(resolved)
            return merged, None
        if isinstance(resolved, list):
            merged["items"] = resolved
            return merged, None
    return resolved, None


def resolve_ref_str(raw: Any) -> Tuple[Any, Optional[str]]:
    """문자열 봉투(JSON)도 받는 해소판 — 파이프 이음매(_prev_result)는 문자열이다."""
    if isinstance(raw, str):
        s = raw.lstrip()
        if s.startswith("{") and '"ref"' in s[:400]:
            try:
                obj = json.loads(raw)
            except Exception:
                return raw, None
            if is_ref(obj):
                return resolve_ref(obj)
        return raw, None
    return resolve_ref(raw)


# ── 표면 티켓 — 표면 대기가 끊겨도 실행 결과 봉투는 잃지 않는다 (F51-1, 2026-08-27) ──
# 실측 사고: 2분 10초짜리 긴 문장이 **실행을 완주해 파일까지 만들었는데**, MCP 표면
# (mcp_server.execute_ibl)의 HTTP 대기 120초가 먼저 끊겨 {"error": "timed out"} 만 남고
# 최종 봉투(정직 표지 포함)가 증발했다. 실행이 산 채로 결과만 잃는 것은 조합 표현력의
# 실질적 상한이었다. 수리 = 표면이 티켓을 실어 보내면 백엔드가 최종 봉투를 여기(cache
# 계급, 24h gc 동승)에 남기고, 표면은 타임아웃 시 정직한 봉투("실행은 계속 돈다,
# recover 로 회수")를 돌려준다. 회수는 유한 대기의 반복이라 어떤 길이의 실행도 덮는다.
import re as _re

_TICKET_RX = _re.compile(r"^[0-9a-f]{8,32}$")   # 네트워크에서 온 값이 파일명이 된다 — hex 만


def valid_ticket(ticket) -> bool:
    return isinstance(ticket, str) and bool(_TICKET_RX.fullmatch(ticket))


def _ticket_path(ticket: str) -> str:
    return os.path.join(spill_dir(), f"ticket_{ticket}.json")


def _ticket_write(ticket: str, rec: dict) -> None:
    """티켓 기록을 **원자적으로** 쓴다 — 같은 파일을 쓰는 쪽과 읽는 쪽이 다른 스레드다.

    ★2026-09-03 실측(ep2742): 회수가 `status: "unreadable" / Extra data: line 1
    column 224` 를 돌려줬다. 제자리 덮어쓰기라 새 기록(짧음)을 쓰는 중간에 읽으면
    **새 내용 + 옛 꼬리**가 읽혀 JSON 이 깨진다. 그 봉투는 결말이 아닌데 결말처럼
    생겨서 유한 대기가 즉시 풀렸고, 회수가 폴링으로 무너졌다(같은 티켓을 wait 240
    → 200 으로 두 번). tmp+os.replace 면 읽는 쪽은 옛 판 아니면 새 판 **전체**를 본다.
    """
    path = _ticket_path(ticket)
    # tmp 이름은 **쓰는 자마다** 달라야 한다. pid 만으로는 같은 프로세스의 두 스레드가
    # 같은 tmp 를 열어(w = truncate) 서로의 바이트에 겹쳐 쓰고, os.replace 는 그 찢어진
    # 내용을 '원자적으로' 공개한다 — 원자성은 **교체**의 성질이지 내용의 성질이 아니다.
    # 이 경합은 가설이 아니다: ibl_progress 의 규율("좌표는 소유하고 움직임은 공유한다")
    # 대로 병렬 가지·each 행·하위 파이프가 thread_context 승계로 **같은 티켓**에 beat 를
    # 쓰므로, 한 프로세스 안에서 같은 파일을 동시에 쓰는 자가 여럿이다.
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, default=str)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)      # 실패한 판을 디렉토리에 남기지 않는다(gc 는 24h 뒤에나 온다)
        except OSError:
            pass
        raise


# 같은 프로세스의 병렬 가지(each parallel·&)가 한 티켓을 읽고-고치고-쓴다 — 잠금 없이는 서로의 갱신을 지운다(2026-10-27).
# 결말(ticket_finish)도 같은 잠금 아래 — 늦게 읽은 진행 신고가 done 을 running 으로 되살리지 못하게.
_TICKET_LOCK = threading.Lock()
_GC_MIN_INTERVAL_S = 60.0
_last_gc_at = 0.0


def _gc_opportunistic() -> int:
    """티켓 시작마다 부르던 gc 를 프로세스당 60초에 한 번으로 (2026-10-27, 긴문장 99회차 L99-5).

    ticket_begin 은 async 핸들러 안에서 **동기로** 돈다 — 14K 파일 스필 디렉토리를 매 티켓 걷는 0.05~0.13초가
    이벤트 루프 위에 얹혀 모든 요청(회수 포함)을 그만큼 늦췄다. 24h TTL 청소에 분 단위 지연은 뜻이 없다."""
    global _last_gc_at
    now = time.time()
    if now - _last_gc_at < _GC_MIN_INTERVAL_S:
        return 0
    _last_gc_at = now
    return gc()


def ticket_begin(ticket: str) -> bool:
    """실행 시작 표식 — running 상태를 남긴다(끝 표식과 같은 파일을 덮어쓴다).

    표식을 **먼저** 쓰고 청소는 뒤에(2026-10-27 L99-5): 제출 직후 첫 회수가 `unknown`("만료 또는 미탑재")으로
    읽히는 창은 이 함수가 표식을 쓰기 전의 시간 전부다 — 그 앞에는 아무 일도 두지 않는다."""
    if not valid_ticket(ticket):
        return False
    from common.completion_contract import process_identity
    _ticket_write(ticket, {"status": "running", "owner": process_identity(),
                           "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _gc_opportunistic()
    return True


def ticket_progress(ticket: str, progress: dict) -> bool:
    """running 기록의 진행 칸을 **병합**한다 — 결말(done)은 절대 덮지 않는다 (2026-08-29 ⑨).

    실측 배경: 120초 표면 대기를 넘긴 216초 실행을 recover 로 물었더니 `status:
    "running"` 뿐이라 3회 헛폴링 — 어디까지 왔는지 없는 대기는 눈 감은 대기다.
    좌표 소유자(ibl_progress.report_step)가 액션 경계마다 이 함수를 부른다. 진행 신고는
    best-effort 다: 실패해도 조용히(진행 표식이 본 실행을 깨면 안 된다).

    **병합이다, 교체가 아니다 (2026-10-27, 긴문장 99회차 L99-1).** 종전엔 `progress` 를 통째로 바꿨다.
    10-26 부터 판본 2 런타임이 each 행 **안** 모든 액션 경계에서 좌표를 신고하므로, 통째 교체는 beat 이
    쓴 회차(detail)를 수 ms 만에 지웠다 — 회수 표면에서 each 회차가 0/N(09-01 수리 ② 의 라이브 회귀). 규칙:
      · 신고에 든 키(step/of/action …)는 신고 값으로 갱신한다.
      · 좌표 신고(step 또는 action 이 든 신고)의 detail 은 **신고가 품은 것**으로 — 없으면 지운다. 좌표가 each
        밖으로 나갔는데 옛 행이 남으면 거짓이라, 소유자는 자기 좌표가 속한 회차를 동봉한다(report_step).
      · 좌표가 아닌 신고(실행 손잡이 resume/plan_hash — ibl_run_journal.announce)는 detail 을 건드리지 않고,
        좌표 신고도 손잡이를 지우지 않는다 — 끊긴 표면이 티켓으로 run_id 를 되찾는 통로."""
    if not valid_ticket(ticket) or not isinstance(progress, dict):
        return False
    path = _ticket_path(ticket)
    with _TICKET_LOCK:
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
            if rec.get("status") != "running":
                return False
            prog = rec.get("progress") if isinstance(rec.get("progress"), dict) else {}
            incoming = dict(progress)
            detail = incoming.pop("detail", None)
            coordinate = "step" in incoming or "action" in incoming
            prog.update(incoming)
            if isinstance(detail, dict) and detail:
                prog["detail"] = dict(detail)
            elif coordinate:
                prog.pop("detail", None)
            prog["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            rec["progress"] = prog
            _ticket_write(ticket, rec)
            return True
        except Exception:
            return False


def ticket_beat(ticket: str, detail: dict) -> bool:
    """진행 기록의 **detail 칸만** 갱신하고 마지막 움직임 시각을 새로 찍는다 (2026-09-01).

    ticket_progress 와 갈라 두는 이유: 소유자(최외곽)의 좌표(step/of/action)를 안쪽
    실행이 덮으면 좌표가 거짓이 된다 — 09-01 실측에서 단일 step 프로그램
    (`[table:each]` 하나)의 하위 파이프가 자기 `step 2/2` 를 프로그램 좌표로 신고했다.
    여기서는 좌표를 읽지도 쓰지도 않고 detail 만 병합한다. 규약 정본=ibl/ibl_progress.py.
    """
    if not valid_ticket(ticket) or not isinstance(detail, dict):
        return False
    path = _ticket_path(ticket)
    with _TICKET_LOCK:
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
            if rec.get("status") != "running":
                return False
            prog = rec.get("progress")
            if not isinstance(prog, dict):
                prog = {}
                rec["progress"] = prog
            d = prog.get("detail")
            if not isinstance(d, dict):
                d = {}
            d.pop("phase", None)   # 국면은 이 beat 의 몫 — 앞 beat 의 "계산 중" 이 액션 있는 행에 남지 않게(100회차 L100-3)
            d.update(detail)
            prog["detail"] = d
            prog["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            _ticket_write(ticket, rec)
            return True
        except Exception:
            return False


def _progress_note(prog: dict) -> str:
    """running 상태의 사람이 읽는 한 줄 — 좌표 + 회차(detail) + 마지막 움직임.

    분모(of)가 미지(0)여도 좌표는 적는다 (2026-10-27, 긴문장 99회차 L99-2): 10-26 부터 판본 2 런타임은
    호출 번호만 알고 전체 수는 모른다고 of=0 을 보낸다 — 거짓 분모를 만들지 않는 것과 좌표를 숨기는 것은
    다른 일인데, `step and of` 조건이 둘을 묶어 note 에서 step/action 이 영원히 사라졌다(원시 progress 엔 있었다)."""
    parts = []
    d = prog.get("detail") if isinstance(prog.get("detail"), dict) else {}
    computing = d.get("phase") == "compute"   # 액션 없는 each — 좌표의 액션은 끝났고 지금은 계산 중(100회차 L100-3)
    if prog.get("step") or prog.get("action"):
        coord = f"step {prog['step']}" if prog.get("step") else ""
        if coord and prog.get("of"):
            coord += f"/{prog['of']}"
        label = f"{coord} {prog.get('action') or ''}".strip()
        if prog.get("reused"):
            label += "(재사용)"   # 영수증으로 끝난 호출 — 실행하지 않은 읽기를 "진행 중"이라 말하지 않는다
        parts.append(label + (" 뒤" if computing else ""))
    if d.get("row") and d.get("rows"):
        row = f"each {d['row']}/{d['rows']}행"
        if d.get("row_label"):
            row += f"({d['row_label']})"
        parts.append(row + (" 계산 중" if computing else ""))
    if d.get("substep") and d.get("substeps"):
        parts.append(f"하위 step {d['substep']}/{d['substeps']} "
                     f"{d.get('subaction') or ''}".strip())
    if not parts:
        return ("실행이 아직 돌고 있습니다 — 끝날 때까지 기다리려면 같은 회수에 "
                f"wait 초(≤{TICKET_MAX_WAIT_S})를 주세요. 셸 sleep 폴링은 쓰지 마세요.")
    return (f"실행이 아직 돌고 있습니다 — {' · '.join(parts)}{'' if computing else ' 진행 중'}"
            f"(마지막 움직임 {prog.get('updated_at')}). "
            f"이 시각은 진행 좌표의 갱신 시각이며, 변하지 않아도 긴 단계가 실행 중일 수 있습니다. "
            f"끝날 때까지 기다리려면 같은 회수에 wait 초(≤{TICKET_MAX_WAIT_S})를 주세요 — "
            f"셸 sleep 폴링은 쓰지 마세요.")


def ticket_finish(ticket: str, envelope) -> bool:
    """최종 봉투 보관 — 성공이든 실패든 **결말**을 남긴다(모름과 실패는 다른 사건)."""
    if not valid_ticket(ticket):
        return False
    with _TICKET_LOCK:
        _ticket_write(ticket, {"status": "done",
                              "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                              "envelope": envelope})
    return True


def ticket_wait(ticket: str, wait_s=0) -> dict:
    """회수의 **유한 대기** — 결말이 날 때까지 최대 wait 초 기다렸다가 회수한다 (2026-09-01).

    ★왜 생겼나 (09-01 06:00 실측): 회수의 유일한 처방이 "잠시 후 다시 물으세요"뿐이라,
    멈춘 실행을 기다리는 주행이 **셸 `sleep` 으로 대기를 흉내 내다** 무너졌다. 하네스가
    전경 sleep 을 막고 배경 sleep 은 즉시 돌아오니, 대기는 4~5초 간격 폴링이 됐다 —
    폴링 1회 = 모델 왕복 1회. 그 주행의 도구 호출 45건 중 16건(회수 폴링 9 + sleep 7)이
    **기다리는 데만** 쓰였다. 형제 낱말은 이미 답을 갖고 있었다:
    `[self:script]{op:"status", wait: 초}` 의 유한 대기. 같은 값(≤240초)·같은 규율로 옮긴다.

    규율은 종전과 같다 — **대기가 끝나는 것과 실행이 끝나는 것은 다른 사건**이다.
    상한까지 기다려도 안 끝났으면 running 봉투를 그대로 돌려주고 `waited` 로 얼마를
    기다렸는지 말한다(기다림이 끝났을 뿐 실행은 계속 돈다). 결말·미상·형식오류는
    기다릴 이유가 없으므로 즉시 돌아온다.
    """
    try:
        wait_s = float(wait_s or 0)
    except (TypeError, ValueError):
        wait_s = 0.0
    capped = wait_s > TICKET_MAX_WAIT_S
    wait_s = min(max(wait_s, 0.0), float(TICKET_MAX_WAIT_S))
    started = time.time()
    while True:
        env = ticket_recover(ticket)
        # running 이 아니면 기다릴 것이 없다(done=원 봉투 · unknown/invalid=기다려도 안 생김).
        # 단 **읽기 실패(transient)는 결말이 아니다** — 2026-09-03 실측(ep2742)에서 찢어진
        # 읽기가 결말처럼 대기를 즉시 풀어, wait 를 주고도 회수가 폴링이 됐다.
        if not (isinstance(env, dict)
                and env.get("_recovered_from_ticket") != ticket
                and (env.get("status") == "running" or env.get("transient"))):
            break
        left = wait_s - (time.time() - started)
        if left <= 0:
            break
        time.sleep(min(TICKET_POLL_S, left))
    if wait_s and isinstance(env, dict) and env.get("_recovered_from_ticket") != ticket:
        waited = round(time.time() - started, 1)
        if env.get("transient"):
            env["waited"] = waited   # 기다렸는데도 읽기가 계속 실패했다 — 그 사실을 말한다
        if env.get("status") == "running":
            env["waited"] = waited
            env["note"] = (f"{env.get('note') or ''} ★유한 대기 {waited}초가 먼저 끝났습니다 — "
                           f"실행이 죽은 것이 아니라 **기다림이 끝난 것**입니다. 위 '마지막 움직임' "
                           f"시각이 이전 회수 때보다 새로우면 도는 중입니다.").strip()
        if capped:
            env["note"] = f"{env.get('note') or ''} (wait 상한 {TICKET_MAX_WAIT_S}초로 줄임)".strip()
    return env


def ticket_recover(ticket: str) -> dict:
    """티켓의 현재 상태 — 3상태를 뭉개지 않는다(B28-1: '못 봤다'와 '없다'는 다른 사건).

    done    → 보관된 원 봉투(+회수 표식)
    running → 아직 도는 중(started_at 동봉) — 기다리려면 ticket_wait(유한 대기). 다시
    unknown → 기록 없음: 24h 만료 **또는** 티켓 미탑재 실행 — 어느 쪽인지 여기선 모른다
    """
    if not valid_ticket(ticket):
        return {"success": False, "status": "invalid",
                "error": "ticket 형식이 아닙니다 — hex 8~32자."}
    rec, read_error = None, None
    for attempt in range(3):
        # 읽기 실패는 대개 **찰나**다(쓰는 중간을 봤다) — 결말로 단정하기 전에 다시 본다.
        # 원자적 쓰기(_ticket_write)가 근본 수리이고 이 재시도는 옛 판 기록·다른
        # 프로세스가 남긴 파일에 대한 이중 방어다.
        try:
            with open(_ticket_path(ticket), encoding="utf-8") as f:
                rec = json.load(f)
            break
        except FileNotFoundError:
            return {"success": False, "status": "unknown",
                    "error": (f"티켓 {ticket} 의 기록이 없습니다 — 보관 만료({SPILL_TTL_S // 3600}h)"
                              "였거나, 티켓 없이 시작된 실행입니다. 어느 쪽인지는 판정 불능입니다.")}
        except Exception as e:
            read_error = e
            if attempt < 2:
                time.sleep(0.05)
    if rec is None:
        return {"success": False, "status": "unreadable", "transient": True,
                "error": (f"티켓 기록을 읽지 못했습니다: {read_error}"),
                "note": ("이것은 **실행에 대한 사실이 아니라 읽기 실패**입니다 — 실행은 계속 "
                         "돌고 있을 수 있습니다. 같은 회수를 wait 초와 함께 다시 부르세요.")}
    if rec.get("status") == "running":
        from common.completion_contract import owner_alive
        if owner_alive(rec.get('owner')) is False:
            return {'success': False, 'status': 'interrupted', 'ticket': ticket,
                    'execution_status': 'unconfirmed',
                    'error': '실행 소유 프로세스가 종료되었습니다. 저장된 실행 기록으로 복구하고 자동 재제출하지 마세요.'}
        out = {"success": True, "status": "running",
               "started_at": rec.get("started_at"),
               "note": ("실행이 아직 돌고 있습니다 — 끝날 때까지 기다리려면 같은 회수에 "
                        f"wait 초(≤{TICKET_MAX_WAIT_S})를 주세요. 셸 sleep 폴링은 쓰지 마세요.")}
        prog = rec.get("progress")
        if isinstance(prog, dict):
            # 진행 동봉(2026-08-29 ⑨) — 헛폴링 방지: 어느 step 이 언제부터 돌고 있는지.
            # 2026-09-01: 회차(detail)도 함께 — 좌표만으로는 팬아웃의 몇 번째 행인지
            # 알 수 없어 멈춤과 느림이 구별 불가였다.
            out["progress"] = prog
            out["note"] = _progress_note(prog)
        return out
    env = rec.get("envelope")
    if isinstance(env, dict):
        env.setdefault("_recovered_from_ticket", ticket)
        return env
    return {"success": True, "status": "done", "result": env,
            "_recovered_from_ticket": ticket}
