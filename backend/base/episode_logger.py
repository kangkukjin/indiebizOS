"""
episode_logger.py - 에피소드 단위 실행 로그 기록
IndieBiz OS Core

사용자 명령 → 최종 응답까지를 하나의 에피소드로 기록한다.
stdout을 가로채서 에피소드 진행 중 print 출력을 버퍼에 수집하고,
에피소드 종료 시 DB에 저장한다.

★동시성: 에피소드는 **실행 컨텍스트별**로 격리된다(contextvars). 여러 프로젝트 창이
동시에 명령을 내려도(= 여러 asyncio 태스크/executor 스레드가 겹쳐 돌아도) 각자의 버퍼에
담겨 로그·요약이 섞이지 않는다. 한 에피소드가 이벤트루프 스레드(인지 파이프라인)와
executor 스레드(run_stream)에 걸쳐 있어도, executor 디스패치 시 `copy_context()`로
컨텍스트를 넘기면 같은 에피소드 객체로 모인다(api_websocket 의 run_stream submit 참조).

- episode_log: 전체 로그 (최근 MAX_EPISODES 개만 보존)
- episode_summary: 요약 지표 (영구 보존)
"""

import json
import uuid
import hashlib
from typing import Optional
import os
import re
import sys
import sqlite3
import contextvars
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from runtime_utils import get_base_path
from logging_utils import mask_secrets
from trajectory_payload import encode_payload, ensure_payload_guards

# 창 크기 — 몸이 자기 삶을 되짚는 롤링 창(2026-09-07 1000→10000, 사용자 지시).
# 실측 기준선: 1행당 episode_log 21KB + 궤적 15KB ≒ 37KB, 하루 약 24주행
# → 10000칸 ≒ 400일치 ≒ world_pulse.db 370MB 대. 읽는 쪽 질의는 전부
# LIMIT 또는 날짜 창이라 창 크기에 비례해 무거워지지 않는다.
MAX_EPISODES = 10000

# ─── 로그 절단 표식 — 단일 진실 ───────────────────────────────────────────────
# 로그로 흘려보내는 긴 값(도구 인자·결과·IBL 코드)은 자를 수밖에 없지만, **자른 사실과
# 자른 양은 반드시 남긴다**. 표식이 없으면 읽는 쪽이 "짧은 값"과 "잘린 값"을 정규식
# 실패로 *추정*해야 하고(2026-08-22 실측: ibl_composition_metrics 가 그렇게 셌다),
# 추정은 이스케이프 깨진 값을 절단으로 오분류한다 — 침묵 클램프(pitfall_silent_clamp)
# 부류의 로그 판이다. 모양이 두 벌이면 그 자체가 드리프트라 여기 한 벌만 둔다.
_TRUNC_MARK_FMT = "…(+{n}자)"
TRUNC_MARK_RE = re.compile(r"…\(\+(\d+)자\)$")


def truncate_for_log(text: str, cap: int) -> str:
    """cap 문자를 넘으면 자르고 숨긴 글자수를 표식으로 남긴다.

    읽는 쪽 계약: 반환값이 TRUNC_MARK_RE 에 걸리면 절단분이다. group(1) = 숨긴 문자수,
    원문 길이 = cap + group(1). 걸리지 않으면 **완전 관측분**임이 보장된다."""
    text = text if isinstance(text, str) else str(text)
    if cap <= 0 or len(text) <= cap:
        return text
    return text[:cap] + _TRUNC_MARK_FMT.format(n=len(text) - cap)


def hidden_chars(text: str) -> int:
    """로그에서 읽은 값이 절단분이면 숨겨진 문자수, 아니면 0."""
    m = TRUNC_MARK_RE.search(text or "")
    return int(m.group(1)) if m else 0


def strip_trunc_mark(text: str) -> str:
    """표식을 떼어 낸 본문(절단분이 아니면 그대로)."""
    return TRUNC_MARK_RE.sub("", text or "")

# 주행기록의 출처 — 'usage'(실사용) / 'test'(시험 프로세스). 판정 정본은 base 층 한 벌.
# ★기록은 지우지 않고 표식만 붙인다(B18-2): 시험도 자기 행을 읽어야 하고(배터리가
# start/end 를 직접 부른다), 지운 기록은 되살릴 수 없다. 읽는 쪽이 기본값으로 거른다.
def _episode_source() -> str:
    try:
        from runtime_utils import in_test_process
        from thread_context import get_isolated_origin
        return "test" if in_test_process() else (get_isolated_origin() or "usage")
    except Exception:
        return "usage"


# 현재 실행 컨텍스트의 에피소드 — 태스크/스레드 로컬(asyncio 태스크별 격리, copy_context 로 전파).
# 전역 단일 _active/_buffer 를 대체한다(동시 에피소드 충돌·강제종료·교차오염 제거).
_current_episode: contextvars.ContextVar = contextvars.ContextVar(
    "indiebiz_episode", default=None
)
_live_episode_lock = threading.RLock()
_live_episodes = {}

# episode 이 없는 직접 IBL 표면(앱/수동/원격)도 같은 궤적 척추를 쓴다. 이 값은
# contextvars 라 asyncio.to_thread/copy_context 경계를 따라가며, 중첩 실행은 바깥 run 을
# 그대로 상속한다. episode memory 와 달리 원문을 담지 않고 사건의 순서·참조만 나른다.
_current_trajectory: contextvars.ContextVar = contextvars.ContextVar(
    "indiebiz_trajectory", default=None
)


def trajectory_run_id(task_id: str = "") -> str:
    """task 가 있으면 어디서 계산해도 같은 run id, 없으면 새 run id.

    task_id 원문을 run id 로 재사용하지 않는 이유는 외부 표면에 내부 접두사/식별자를
    그대로 노출하지 않기 위해서다. 조인은 이 함수 한 벌로 결정적으로 재계산한다.
    """
    if task_id:
        digest = hashlib.sha256(str(task_id).encode("utf-8", "replace")).hexdigest()[:20]
        return f"run_{digest}"
    return f"run_{uuid.uuid4().hex}"


class _Trajectory:
    """한 run 의 사건 순번. episode 와 직접 IBL 양쪽이 같은 모양을 쓴다."""
    __slots__ = ("run_id", "parent_run_id", "episode_id", "task_id", "seq", "lock")

    def __init__(self, run_id: str, task_id: str = "", parent_run_id: str = ""):
        self.run_id = run_id
        self.parent_run_id = parent_run_id or ""
        self.episode_id = None
        self.task_id = task_id or ""
        self.seq = 0
        self.lock = threading.Lock()


def _current_trace():
    ep = _current_episode.get(None)
    if ep is not None:
        return ep.trajectory
    return _current_trajectory.get(None)


def episode_task_id() -> str:
    """명시 바인딩된 에피소드 신원. 워커는 이 값을 thread-local에 복원한다."""
    ep = _current_episode.get(None)
    return ep.task_id if ep is not None else ""


@contextmanager
def trajectory_scope(task_id: str = "", parent_run_id: str = "", episode_id=None):
    """episode 밖 실행에 run 을 세운다. 이미 run 안이면 중첩 생성하지 않는다.

    episode_id/parent_run_id: 재진입 봉투(MCP→/ibl/execute 등)가 복원한 부모 신원 —
    contextvar 는 프로세스 경계를 못 건너므로, 부모가 env/헤더→payload 로 실어 보낸
    값을 여기서 채택해 자식 run 이 같은 척추(episode)에 걸리게 한다(task_id 복원 선례)."""
    existing = _current_trace()
    if not task_id:
        try:
            from thread_context import get_current_task_id
            task_id = get_current_task_id() or ""
        except Exception:
            task_id = ""
    # MCP로 같은 백엔드에 돌아온 호출도 주행의 steps/usage에 합산한다.
    # episode ID와 task ID가 모두 일치하는 활성 턴만 채택한다.
    with _live_episode_lock:
        parent = _live_episodes.get(episode_id)
    if (parent is not None and parent.task_id == task_id and task_id
            and _current_episode.get(None) is None
            and (existing is None or (existing.episode_id == parent.episode_id and existing.task_id == task_id))):
        token = _current_episode.set(parent)
        try:
            yield parent.trajectory
        finally:
            _current_episode.reset(token)
        return
    if existing is not None:
        yield existing
        return
    trace = _Trajectory(trajectory_run_id(task_id), task_id, parent_run_id)
    if episode_id is not None:
        try:
            trace.episode_id = int(episode_id)
        except (TypeError, ValueError):
            pass
    token = _current_trajectory.set(trace)
    try:
        yield trace
    finally:
        _current_trajectory.reset(token)


@contextmanager
def resume_episode_trajectory(episode_id):
    """재기동 후 영속 후처리를 원래 에피소드 run에 연결한다. 종료 시 문맥을 복원한다."""
    row = None
    if episode_id is not None:
        conn = _db_for(episode_id)
        try:
            row = conn.execute("SELECT run_id, task_id, parent_run_id FROM episode_log WHERE id=?",
                               (episode_id,)).fetchone()
        finally:
            conn.close()
    trace = None
    if row and row["run_id"]:
        trace = _Trajectory(row["run_id"], row["task_id"], row["parent_run_id"])
        trace.episode_id = episode_id
    with captured_trajectory(trace):
        yield trace


@contextmanager
def captured_trajectory(trace, *, task_id=None):
    """서버가 보관한 궤적만 잠시 연결한다. 손잡이가 없으면 호출자 궤적도 가린다."""
    if not isinstance(trace, _Trajectory) or (task_id is not None and trace.task_id != task_id):
        trace = None
    # 워커에 남아 있는 다른 턴 신원으로 쓰지 않는다.
    ep_token = _current_episode.set(None)
    trace_token = _current_trajectory.set(trace)
    try:
        yield trace
    finally:
        _current_trajectory.reset(trace_token)
        _current_episode.reset(ep_token)


def capture_trace():
    """현재 컨텍스트의 궤적 손잡이 — 스레드 이음매가 신원을 나르는 통로.

    thread_context.snapshot() 이 threading.local 과 함께 이 손잡이를 떠 가고,
    restore() 가 워커 쪽에서 adopt_trace() 로 건다. contextvar 는 스레드 이동에
    자동 전파되지 않아, 이 한 쌍이 없으면 워커의 쓰기·사건이 run 에서 고아가 된다
    (2026-08-29 실측: write_ledger run 0%·ibl.* episode_id 98% 결손의 뿌리)."""
    return _current_trace()


def adopt_trace(trace):
    """capture_trace() 손잡이를 현재 컨텍스트에 건다(워커 스레드 쪽).

    ★None 도 반드시 set 한다 — 풀 스레드는 재사용되므로, 이전 작업의 trace 가
    contextvar 에 잔류하면 다음 무관한 작업의 사건이 남의 run 에 실린다."""
    _current_trajectory.set(trace if isinstance(trace, _Trajectory) else None)


def current_trajectory_identity() -> dict:
    """write/task 원장이 같은 run 을 나르기 위한 작은 공개 봉투."""
    tr = _current_trace()
    if tr is None:
        return {"run_id": "", "parent_run_id": "", "episode_id": None}
    return {"run_id": tr.run_id, "parent_run_id": tr.parent_run_id,
            "episode_id": tr.episode_id}


def record_trajectory_event(kind: str, data: dict = None):
    """현재 run 에 순번 있는 사건 한 건. 원문/내용 대신 작은 메타데이터만 허용한다.

    실패해도 본 실행을 깨지 않는 관측 훅이다. 데이터는 비밀 마스킹 뒤 4096자로 제한하며,
    큰 본문은 호출자가 hash/ref/length 로 바꿔 싣는 것이 계약이다.
    """
    tr = _current_trace()
    if tr is None or not kind:
        return None
    try:
        with tr.lock:
            encoded = encode_payload(data)
            seq = _save_trajectory_event(tr, str(kind)[:80], encoded)
            tr.seq = max(tr.seq, seq)
        return {"run_id": tr.run_id, "event_seq": seq, "episode_id": tr.episode_id}
    except Exception as exc:
        from logging_utils import get_logger
        get_logger(__name__).warning("궤적 사건 저장 실패 (%s): %s", str(kind)[:80], type(exc).__name__)
        return None


# ── 버퍼 무손실 청소 ──────────────────────────────────────────────────────
# 에피소드 *버퍼에만* 적용한다(터미널 출력은 _original 로 전문 유지 → 라이브 디버깅 무손실).
# ANSI 색상코드와 tqdm 진행바는 *의미 내용이 0* 인 순수 포맷팅이라 빼도 무손실 — 반성/판정
# 에이전트가 궤적을 읽을 때 노이즈에 파묻히지 않게 한다. httpx·라운드 로그 등 '의미적'
# 라인은 실패 진단의 증거일 수 있어 남긴다. 요약 추출기(_extract_and_save_summary)가 의존
# 하는 마커 라인([무의식]/[Gemini] 라운드/score=/latency= 등)은 평문이라 무영향.
_ANSI_RE = re.compile(
    r'\x1b\[[0-9;?]*[ -/]*[@-~]'          # CSI (색상·커서)
    r'|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)'  # OSC (하이퍼링크·타이틀)
    r'|\x1b[@-Z\\-_]'                      # 기타 Fe 이스케이프
)
_PROGRESS_RE = re.compile(r'\d+%\||\bit/s\]|Batches:\s')


def _denoise_for_buffer(text: str) -> str:
    """버퍼 적재용 무손실 청소 — ANSI/OSC 이스케이프 제거 + tqdm 진행바 스팸 제거.

    의미 내용은 보존한다(마커·httpx·에러 라인 그대로). 진행바는 캐리지리턴 갱신이라
    내용이 0 → 통째로 버린다. 이스케이프가 write 청크 경계에 걸려 조각날 수 있으나
    (best-effort) 대부분의 포맷 메시지는 한 청크 안에 온전히 들어온다."""
    text = _ANSI_RE.sub('', text)
    if '\r' in text and _PROGRESS_RE.search(text):
        return ''
    return text


class _Episode:
    """단일 에피소드의 격리 상태 — 컨텍스트별로 하나씩, 자기 버퍼를 소유한다."""
    __slots__ = ("agent", "user_message", "started_at", "buffer", "project_id", "episode_id",
                 "steps", "task_id", "trajectory", "member")

    def __init__(self, agent: str, user_message: str, project_id: str = "",
                 task_id: Optional[str] = None):
        self.agent = agent
        self.user_message = mask_secrets(user_message or "")[:500]
        self.started_at = datetime.now()
        self.buffer = []
        self.project_id = project_id or ""
        self.episode_id = None  # END 저장 후 DB row id — 백그라운드 증류 로그 재합류(refresh)용
        self.steps = []  # 구조화 스텝 원장 (notify_round/record_role_switch — 정규식 회수 대체)
        # 태스크 컨텍스트 — write_ledger(쓰기 관문 원장)와의 조인 키(2026-08-21).
        # ★명시 바인딩이 우선한다(2026-09-06 ep2904/2905): WebSocket 핸들러는 이벤트 루프
        #   *한 스레드*에서 여러 턴을 동시에 연다 — threading.local 의 task_id 는 그 스레드
        #   안에서 전역이라, 새 턴이 시작 시점에 상속하는 값은 *아직 도는 다른 턴의* 태스크다
        #   (시스템 AI 턴이 설계 에이전트의 task_e64c9313 을 물려받아 run 을 공유·조기 종료,
        #   30일 12건). 자기 태스크를 아는 진입점은 task_id= 로 넘긴다. None 일 때만 상속
        #   (동기 진입점: 워커 스레드 한 턴 = 한 컨텍스트라 상속이 옳다). 비면 여기서 발급.
        self.task_id = ""
        if task_id is not None:
            self.task_id = str(task_id or "")
        else:
            try:
                from thread_context import get_current_task_id
                self.task_id = get_current_task_id() or ""
            except Exception:
                pass
        # 진짜 에피소드에는 시작 사건부터 신원이 있어야 한다. contextvar만 바꾸므로
        # 비동기 표면에서 이웃 턴의 thread-local에 새 ID를 누출하지 않는다.
        self.task_id = self.task_id or f"task_{uuid.uuid4().hex}"
        self.trajectory = _Trajectory(trajectory_run_id(self.task_id), self.task_id)
        self.member = _in_member()   # 어느 원장에 남는가 — 시작한 주체로 정하고 끝까지 따라간다


class EpisodeLogger:
    """stdout을 가로채서 에피소드 단위로 로그를 수집한다(실행 컨텍스트별 격리)."""

    _original_stdout = None
    _original_stderr = None

    @classmethod
    def install(cls):
        """서버 시작 시 1회 호출. stdout/stderr를 래핑 + 자기 스키마 보장."""
        if cls._original_stdout is not None:
            return  # 이미 설치됨
        cls._original_stdout = sys.stdout
        cls._original_stderr = sys.stderr
        sys.stdout = _TeeWriter(cls._original_stdout)
        sys.stderr = _TeeWriter(cls._original_stderr)
        # writer 가 자기 테이블을 소유 — 이전엔 world_pulse._init_pulse_db() 에만 있어,
        # 그게 안 도는 몸(폰 진입점)에선 INSERT 가 조용히 실패했다(테이블 부재).
        # 이제 로거가 직접 보장 → 어느 몸에서든 기록된다(world_pulse 의존 제거).
        _ensure_episode_tables()
        _sweep_orphan_episodes()
        # 재기동 관문 회수 (2026-09-02): 지연 적용이 세운 written 관문은 이 부팅이 곧 그 리로드.
        # 부팅이 곧 회수다 — 사람/AI 의 다음 단계에 맡기지 않는다(TTL 은 폴백).
        try:
            from reload_gate import clear_at_boot
            if clear_at_boot(get_base_path()):
                print("[boot] 재기동 관문 회수 — 지연 적용 리로드 완료")
        except Exception:
            pass

    @classmethod
    def start_episode(cls, agent: str, user_message: str, project_id: str = "",
                      task_id: Optional[str] = None):
        """에피소드 시작 — 현재 실행 컨텍스트에 새 에피소드를 건다.

        task_id: 이 턴이 소유한 태스크(명시 바인딩). 이벤트 루프 스레드처럼 여러 턴이 한
        스레드를 공유하는 진입점은 반드시 넘긴다 — thread-local 상속은 이웃 턴의 태스크를
        물려받는다(2026-09-06 ep2905). None = 상속(동기 워커 스레드 진입점).
        비어 있으면 독립 ID를 발급하고, cognitive_stream이 워커 문맥에 복원한다.

        ★동시 실행은 충돌하지 않는다: contextvar 는 태스크/스레드 로컬이라, 다른 태스크가
        시작한 에피소드는 여기서 보이지 않는다(옛 전역 _active 의 '강제종료' 충돌이 사라짐).
        같은 컨텍스트에 미종료 에피소드가 남아 있으면(이른 return 등 누락) 먼저 박제해 보존한다.

        project_id: 종료 시 조종실 '액티브 프로젝트' 유령 청소용(_finalize). 창닫힘 뒤 thread-hop
        누수 방어 — sysai 청소와 대칭."""
        # ★회수는 부팅 전용이 아니다 (2026-09-06 ep2897). 부팅 sweep 은 *그때 열려 있던* 행만
        #   본다 — 부팅 뒤에 태어나 죽은 고아는 sweep 이 아예 본 적이 없어 _arm_resweep 도 안
        #   걸리고, 백엔드가 살아 있는 한 영영 NULL 로 남는다(ep2897: 10:04 위임 턴, 주인 죽음,
        #   일은 10:33 에 다 끝냈는데 원장은 계속 '도는 중'이라 말했다). 새 턴을 여는 손이 지난
        #   고아를 회수한다 — 부팅은 그 특수 사례일 뿐이다. 살아 있는 턴은 owner 생사 검사가
        #   그대로 보존하고, 이 시점엔 자기 행이 아직 없어(_open_episode 前) 자해도 없다.
        try:
            _sweep_orphan_episodes(announce_idle=False)
        except Exception:
            pass          # 회수 실패가 턴 시작을 막지 않는다 — 관측 훅의 계약
        stale = _current_episode.get(None)
        if stale is not None:
            # 아직 contextvar 가 stale 이라 이 print 는 stale 버퍼에 기록된다 —
            # 원장에서 salvage(미종료 박제)를 정상 종료와 구분하는 표식 (2026-08-10:
            # 최근 200건 중 12건이 START 만 있는 고아로 발견, 원인 추적용)
            print(f"[Episode SALVAGE] 미종료 에피소드 박제 — 같은 컨텍스트에 새 시작 "
                  f"(agent={agent}, 새 메시지 동일 여부는 원장 비교)")
            cls._finalize(stale)  # 같은 컨텍스트의 누락 에피소드 salvage (데이터 보존)
        ep = _Episode(agent, user_message, project_id, task_id=task_id)
        _current_episode.set(ep)
        # ★행을 먼저 만든다 — 이 턴이 리로드로 죽어도 기록은 남는다(_open_episode 참조).
        ep.episode_id = _open_episode(ep.started_at, agent, mask_secrets(ep.user_message),
                                      ep.task_id, ep.trajectory.run_id,
                                      ep.trajectory.parent_run_id, member=ep.member)
        ep.trajectory.episode_id = ep.episode_id
        if ep.episode_id is not None:
            with _live_episode_lock:
                _live_episodes[ep.episode_id] = ep
        record_trajectory_event("request.received", {
            "message_sha256": hashlib.sha256((ep.user_message or "").encode(
                "utf-8", "replace")).hexdigest(),
            "message_chars": len(ep.user_message or ""),
            "agent": agent or "",
            "task_id": ep.task_id,
        })
        # 시작 마커 — contextvar 가 ep 로 설정된 뒤 print → write() 가 ep.buffer 로 캡처
        _msg_preview = mask_secrets(user_message or "")[:80].replace("\n", " ")
        print(f"[Episode START] agent={agent} message={_msg_preview!r}")

    @classmethod
    def end_episode(cls):
        """현재 컨텍스트의 에피소드 종료 → DB 저장 → 요약 추출 → 오래된 것 삭제."""
        ep = _current_episode.get(None)
        if ep is None:
            return
        # 종료 마커 — contextvar 가 아직 ep 라 캡처되어 log_text 에 포함
        _total_ms = int((datetime.now() - ep.started_at).total_seconds() * 1000)
        print(f"[Episode END] agent={ep.agent} total_ms={_total_ms}")
        # 늦은 캡처 — 태스크가 에피소드 시작 *뒤*에 생기는 진입점(WS 등) 커버.
        # ★진입점 finally 가 clear_current_task_id 를 end_episode 보다 먼저 부르면
        # 여기서도 빈다 — 그 경로는 시작 캡처가 이미 받았어야 한다(2중의 이유).
        if not ep.task_id:
            try:
                from thread_context import get_current_task_id
                ep.task_id = get_current_task_id() or ""
            except Exception:
                pass
        record_trajectory_event("run.ended", {"total_ms": _total_ms})
        _current_episode.set(None)  # 컨텍스트 비움(같은 태스크 다음 메시지로 누수 방지)
        cls._finalize(ep)

    @classmethod
    def _finalize(cls, ep: "_Episode"):
        """에피소드 1건을 DB에 저장 + 요약 추출. 컨텍스트 토글과 무관한 순수 저장.

        end_episode 와 start_episode 의 salvage 가 모두 지나는 단일 choke point이므로,
        런 종료 시 조종실 '액티브 프로젝트'의 sysai 유령 등록을 여기서 확정 청소한다.
        (등록/해제 스레드가 달라 _active_work 스레드-키 대칭이 깨지는 누수 방어)."""
        with _live_episode_lock:
            if _live_episodes.get(ep.episode_id) is ep:
                del _live_episodes[ep.episode_id]
        # 저장과 독립적으로 먼저 청소 — 저장이 실패해도 유령은 반드시 사라진다.
        # 등록/해제 스레드가 갈리는 thread-hop(자기반성 턴 등) 누수를 에피소드 END 에서 확정 청소.
        if (ep.agent or "") == "system_ai":
            try:
                from thread_context import clear_sysai_active_work
                clear_sysai_active_work()
            except Exception:
                pass
        else:
            # 프로젝트 런: 이 에피소드의 project_id/agent 로 유령 청소(창닫힘 뒤 busy 오표시 방어).
            # started_at_max = 이 런 시작 이하만 → 같은 프로젝트의 더 나중 동시 런은 보존.
            try:
                from thread_context import clear_project_active_work
                clear_project_active_work(
                    project_id=ep.project_id, agent_name=(ep.agent or ""),
                    started_at_max=ep.started_at.timestamp() + 1.0)
            except Exception:
                pass
        try:
            # ★비밀 마스킹은 반드시 여기(합쳐진 전체 텍스트)에서 — _TeeWriter.write 의 청크
            # 단위로 하면 키가 청크 경계에서 쪼개져 패턴을 비껴간다. 도구 결과로 설정 파일
            # (apiKey 등)을 읽어도 자격증명이 DB에 평문 영속되지 않는다.
            log_text = mask_secrets("".join(ep.buffer))
            user_message = mask_secrets(ep.user_message)
            total_ms = int((datetime.now() - ep.started_at).total_seconds() * 1000)
            # 개설된 행을 닫는다(없으면 INSERT 폴백). salvage 경로도 여기를 지나므로
            # 미종료 행이 중복 INSERT 되지 않고 그 자리에서 닫힌다.
            episode_id = _close_episode(ep.episode_id, ep.started_at, ep.agent,
                                        user_message, log_text, total_ms, ep.task_id,
                                        ep.trajectory.run_id,
                                        ep.trajectory.parent_run_id, member=ep.member)
            if episode_id:
                ep.episode_id = episode_id  # 백그라운드 증류(refresh_episode)가 이 행에 로그를 덧붙임
                _extract_and_save_summary(episode_id, ep.started_at, ep.agent, user_message,
                                          log_text, total_ms, steps=ep.steps,
                                          run_id=ep.trajectory.run_id)
                _cleanup_old_episodes(keep_id=episode_id)   # 방금 쓴 행은 축출 후보가 아니다
        except Exception as e:
            # 에피소드 기록 실패가 시스템에 영향 주면 안 됨
            if cls._original_stdout:
                cls._original_stdout.write(f"[EpisodeLogger] 저장 실패: {e}\n")


    @classmethod
    def current(cls):
        """현재 실행 컨텍스트의 에피소드 객체(없으면 None) — 백그라운드 증류가 참조를 쥐고
        완료 후 refresh_episode 로 자기 로그를 에피소드에 재합류시키는 용도."""
        return _current_episode.get(None)

    @classmethod
    def refresh_episode(cls, ep):
        """이미 저장된 에피소드 행의 log 를 버퍼 현재 상태로 재저장.

        _after_response 백그라운드화로 증류 로그가 [Episode END] *이후*에 버퍼에 쌓인다
        (copy_context 로 같은 _Episode 를 공유). END 시점 저장본엔 그 꼬리가 없으므로,
        증류 완료 시 이 메서드가 행을 갱신해 진단 가시성을 보존한다(ep889 부류 분석이
        이 로그에 의존). total_ms·ended_at 은 턴 기준 측정이라 건드리지 않는다.
        아직 END 전이면(episode_id 없음) 버퍼가 END 저장에 통째로 실리므로 no-op."""
        if ep is None or getattr(ep, "episode_id", None) is None:
            return
        try:
            conn = _db_for(member=getattr(ep, "member", False))
            conn.execute(
                "UPDATE episode_log SET log = ? WHERE id = ?",
                # ★_finalize 와 같은 마스킹 필수 — 이 경로가 END 저장본을 통째로 덮으므로,
                #   여기서 빠지면 증류를 거친 에피소드마다 마스킹이 조용히 무효가 된다.
                (mask_secrets("".join(ep.buffer)), ep.episode_id),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass  # 로그 재합류 실패가 시스템에 영향 주면 안 됨


# ============ 구조화 스텝 원장 (2026-08-14 — 정규식 회수의 은퇴) ============
# 배경: execution_rounds 를 `[Gemini] 라운드` 정규식으로 회수하다가, 프로바이더 전환
# (gemini→anthropic/claude_code)만으로 관측이 조용히 끊겼다(최근 200 에피소드 스텝 0건
# 실측 — 관측이 프로바이더 print 문구에 결박되는 구조 자체가 결함). 이제 프로바이더
# 루프가 notify_round() 를 부르고(프로바이더 무관 단일 어휘), 역할 전환은
# record_role_switch() 가 남긴다. 에피소드 저장이 이 원장을 1차 소스로 쓰고,
# 정규식은 과거 호환 폴백으로만 남는다.
# ★반드시 클래스 정의 *뒤*에 둘 것 — 클래스 본문 중간에 모듈 함수를 끼우면 뒤의
#   메서드가 마지막 함수의 중첩 지역 함수로 삼켜진다(2026-08-15 refresh_episode 실측:
#   py_compile 은 통과하고 메서드만 조용히 사라진다. 가드=test_step_ledger 의
#   메서드 집합 스냅샷 단언).

_current_role: contextvars.ContextVar = contextvars.ContextVar("indiebiz_step_role")


def set_step_role(role: str):
    """현재 컨텍스트의 스텝 역할 태그 설정 (역할 전환 헬퍼가 호출). None/""=기본 execution."""
    _current_role.set(role or "")


def notify_round(provider: str, model: str, round_no: int, budget: int):
    """프로바이더 도구 루프의 라운드 시작 1건 — 사람용 마커 print + 구조화 기록.

    print 는 기존 `[<프로바이더>] 라운드 N/M 시작` 포맷을 보존(사람 습관·기존 로그 연속성),
    관측의 진실 소스는 steps 원장이다. 에피소드 컨텍스트 밖(테스트 등)이면 print 만."""
    from model_call_context import fields
    call = fields(next_round=True)
    role = call.get("role") or _current_role.get("") or "execution"
    print(f"[{provider}] 라운드 {round_no}/{budget} 시작"
          + (f" (role={role})" if role != "execution" else ""))
    ep = _current_episode.get(None)
    if ep is not None:
        ep.steps.append({"event": "round", "provider": provider, "model": model,
                         "round": round_no, "budget": budget, "role": role, **call})
    # MCP 재진입은 _Episode 없이 trajectory만 복원한다. 원샷도 그 척추에 기록한다.
    record_trajectory_event("model.round", {
        "provider": provider, "model": model, "round": round_no,
        "budget": budget, "role": role, **call,
    })


def notify_usage(provider: str, model: str, latency_ms: float, usage: dict):
    """모델 호출 1건의 지연·토큰 — 구조화 스텝 원장 기록.

    (2026-09-07) consciousness_ms 관측이 `latency=` 정규식(옛 Gemini 산문)에 결박돼
    프로바이더 전환(2026-07-12)만으로 조용히 끊겼던 결함의 수리 — notify_round 와
    같은 처방이다. 모든 프로바이더가 record_usage 한 곳을 지나므로 여기 한 줄이면
    산문 방언(지연=Nms · latency=Nms · result Nms)을 더는 읽지 않아도 된다.
    역할 태그는 set_step_role 의 컨텍스트값 — 의식·무의식·평가가 스스로 갈린다."""
    ep = _current_episode.get(None)
    role = _current_role.get("") or "execution"
    from model_call_context import fields
    step = {"event": "usage", "role": role, "latency_ms": int(latency_ms), **fields(),
            "accounting": "billable_usage", "usage_id": uuid.uuid4().hex}
    if provider:
        step["provider"] = provider
    if model:
        step["model"] = model
    for k in ("input", "output", "cache_read", "cache_create", "reasoning"):
        if usage and usage.get(k) is not None:
            step[k] = int(usage[k])
    if ep is not None:
        ep.steps.append(step)
    record_trajectory_event("model.usage", step)


def notify_response_snapshot(provider: str, model: str, response_id: str, usage: dict,
                             block_types: list):
    """동일 응답의 누적 스냅샷. 본문 없이 usage 총계와 별도의 분석 내역을 남긴다.

    run/provider/role/response_id로 묶어 각 usage 필드의 최댓값을 읽는다.
    스냅샷끼리 또는 model.usage와 합산하지 않는다. 사건 시각은 수신 시각이며 API 시작이 아니다.
    """
    from model_call_context import fields, observe_usage
    observe_usage(usage, snapshot=True, response_id=response_id)
    data = {**fields(), "provider": provider, "model": model, "response_id": response_id,
            "role": _current_role.get("") or "execution", "block_types": block_types,
            "accounting": "response_cumulative_snapshot"}
    data.update({k: int(usage[k]) for k in ("input", "output", "cache_read", "cache_create", "reasoning")
                 if usage.get(k) is not None})
    record_trajectory_event("model.response_snapshot", data)


def record_role_switch(role: str, provider: str, model: str):
    """역할 전환(프로바이더 스왑) 1건 기록 — 어느 프롬프트·모델로 돌았는지의 사후 추적용."""
    ep = _current_episode.get(None)
    if ep is not None:
        ep.steps.append({"event": "switch", "role": role, "provider": provider, "model": model})
        record_trajectory_event("model.switched", {
            "role": role, "provider": provider, "model": model,
        })


class _TeeWriter:
    """stdout/stderr를 원본 + (현재 컨텍스트의) 에피소드 버퍼 양쪽에 쓰는 래퍼.

    현재 실행 컨텍스트에 에피소드가 걸려 있으면 그 버퍼로만 보낸다 — 동시 실행 중인
    다른 에피소드(다른 컨텍스트)나 에피소드 밖 로그(WorldPulse 등)와 섞이지 않는다."""

    def __init__(self, original):
        self._original = original

    def write(self, text):
        if text:
            self._original.write(text)   # 터미널엔 전문(라이브 디버깅 손실 방지)
            ep = _current_episode.get(None)
            if ep is not None:
                cleaned = _denoise_for_buffer(text)  # 버퍼엔 무손실 청소본
                if cleaned:
                    try:
                        ep.buffer.append(cleaned)
                    except Exception:
                        pass

    def flush(self):
        self._original.flush()

    # io 호환 속성
    @property
    def encoding(self):
        return getattr(self._original, 'encoding', 'utf-8')

    @property
    def errors(self):
        return getattr(self._original, 'errors', 'strict')

    def fileno(self):
        return self._original.fileno()

    def isatty(self):
        return self._original.isatty()

    def readable(self):
        return False

    def writable(self):
        return True

    def seekable(self):
        return False


# ============ DB 함수 ============

def _read_db(episode_id=None):
    """읽는 쪽의 연결 — 회원 턴의 도구가 에피소드 원장(주인·다른 회원의 턴)을 읽지 못하게 막는다.
    episode_id 가 회원 번호면 회원 원장을 연다(분석용 단건 조회)."""
    if _in_member():
        raise PermissionError("회원은 에피소드 원장을 읽을 수 없습니다")
    return _db_for(episode_id)


def _in_member() -> bool:
    try:
        from member_runtime import is_member
        return bool(is_member())
    except Exception:
        return False      # 회원 층이 없는 몸(폰 진입점 등)은 언제나 본체


# ─── 회원 턴의 원장 (2026-12-10 사용자 "본체와 회원용으로 나눠") ─────────────────────
# 회원 턴의 에피소드·요약·궤적은 data/member_episodes.db 에 남는다. world_pulse.db 를 읽는
# 곳(회상·되돌아보기·감사·통계)은 손대지 않아도 본체 경험만 본다. 회원 원장의 번호는
# MEMBER_EPISODE_ID_BASE 부터 매긴다 — 두 원장의 번호가 겹치지 않아, 번호를 나르는 곳
# (도는 턴 목록·재기동이 자르는 턴·궤적 재진입)이 번호만 보고 원장을 고른다.
MEMBER_EPISODE_ID_BASE = 1_000_000_000


def is_member_episode_id(episode_id) -> bool:
    try:
        return int(episode_id) >= MEMBER_EPISODE_ID_BASE
    except (TypeError, ValueError):
        return False


def _member_db():
    """data/member_episodes.db 연결 — 스키마는 본체 원장과 같다."""
    db_path = get_base_path() / "data" / "member_episodes.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


def _db_for(episode_id=None, member=None):
    """에피소드가 사는 원장. member 가 주어지면 그것, 아니면 번호로 가른다."""
    if member is None:
        member = is_member_episode_id(episode_id)
    return _member_db() if member else _get_db()


def _get_db():
    """world_pulse.db 연결 — 본체 원장. 회원 턴은 _member_db 에 남는다(2026-12-10).
    읽는 함수는 _read_db 를 거친다."""
    db_path = get_base_path() / "data" / "world_pulse.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


def _save_trajectory_event(trace: "_Trajectory", kind: str, data_json: str) -> int:
    """append-only 사건 저장 + run 안의 다음 순번 원자 할당.

    repair/reload 뒤 같은 task(run)가 다른 프로세스에서 이어져도 MAX+1 을 IMMEDIATE
    트랜잭션 안에서 정하므로 (run_id,event_seq) 충돌이나 순번 되감김이 없다.
    """
    conn = (_db_for(trace.episode_id) if trace.episode_id is not None
            else _db_for(member=_in_member()))
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT COALESCE(MAX(event_seq), 0) FROM trajectory_event WHERE run_id=?",
            (trace.run_id,)).fetchone()
        seq = int(row[0] or 0) + 1
        conn.execute(
            """INSERT INTO trajectory_event
               (run_id, event_seq, episode_id, task_id, parent_run_id, ts, kind, data, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (trace.run_id, seq, trace.episode_id, trace.task_id,
             trace.parent_run_id, datetime.now().isoformat(), kind, data_json,
             _episode_source()),
        )
        conn.commit()
        return seq
    finally:
        conn.close()


# ─── IBL 문장 원문 코퍼스 (2026-09-06 부활) ──────────────────────────────────
# 궤적 원장(trajectory_event)은 설계상 원문을 싣지 않는다(해시·길이·액션 목록, 4KB 캡 —
# test_trajectory_spine 이 지킨다). 에피소드 로그는 CLI 프로바이더 상한(2000자)에서 잘리고,
# 그래서 "몸이 실제로 쓴 IBL 문장 전체 + 성공/실패"를 가진 자리가 없었다 — 사용자가 09-06
# "필요한 정보가 지워지고 있다"며 되살리라 판정했다(언어 실측의 정본).
#
# 자리는 world_pulse.db 다 — 개인 실행 원문이라 배포에 실리지 않는 곳에 둔다. 키는 **원문 해시**(ibl.started 의 code_sha256 과 같은 값)라
# 한 DB 안에서 궤적과 조인된다: 코퍼스가 문장·누계를, 궤적이 최근 MAX_EPISODES 에피소드의
# 회차별 맥락(누가·언제·어느 run·정직 표지)을 든다. 궤적은 에피소드 정리와 함께 지워지지만
# 코퍼스는 영구다(같은 문장은 한 행 — 실측 평균 198자, 중복 제거 뒤 월 수 MB 미만).
# 원문은 mask_secrets 를 거친다. 마스킹이 본문을 바꿨으면 masked=1 — 해시는 원문 기준이라
# 조인 키는 유지되고, 읽는 쪽은 그 행의 code 가 원문과 다름을 안다.
# source 는 B18-2 규율(지우지 않고 표식) — 한 번이라도 실사용이 밟은 행은 'usage' 로 남는다.
# Public names remain stable for existing integrations and tests.
from ibl_code_corpus import _ensure_corpus_table, record_ibl_code


def _ensure_episode_tables():
    """에피소드·궤적 표(_ensure_episode_tables_core) + 원문 코퍼스 표(_ensure_corpus_table) 보장.

    호출처(install·시험 통신하는 이름)는 그대로고, 본체만 둘로 갈린다(2026-09-06)."""
    _ensure_corpus_table()
    _ensure_episode_tables_core()


def _ensure_episode_tables_core():
    """본체·회원 두 원장에 같은 표를 보장한다."""
    for member in (False, True):
        _ensure_episode_tables_in(member)


def _ensure_episode_tables_in(member: bool):
    """episode_log / episode_summary 테이블 보장 (idempotent, CREATE IF NOT EXISTS).

    스키마는 world_pulse._init_pulse_db() 의 것과 동일하다. 거기에도 있지만, world_pulse
    가 안 도는 몸(폰)에서도 기록되도록 writer 가 자기 스키마를 직접 보장한다. 둘 다
    IF NOT EXISTS 라 충돌 없음. 에피소드 기록은 몸 독립이므로 이 의존을 끊는 게 맞다."""
    try:
        conn = _db_for(member=member)
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS episode_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                agent TEXT,
                user_message TEXT,
                log TEXT,
                total_ms INTEGER,
                task_id TEXT,
                run_id TEXT,
                parent_run_id TEXT,
                source TEXT,
                owner TEXT
            );
            CREATE TABLE IF NOT EXISTS episode_summary (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                episode_id INTEGER,
                started_at TEXT NOT NULL,
                agent TEXT,
                user_message TEXT,
                unconscious_decision TEXT,
                consciousness_ms INTEGER,
                execution_rounds INTEGER,
                total_ms INTEGER,
                evaluation_result TEXT,
                steps TEXT,
                run_id TEXT,
                source TEXT
            );
            CREATE TABLE IF NOT EXISTS trajectory_event (
                run_id TEXT NOT NULL,
                event_seq INTEGER NOT NULL,
                episode_id INTEGER,
                task_id TEXT,
                parent_run_id TEXT,
                ts TEXT NOT NULL,
                kind TEXT NOT NULL,
                data TEXT,
                source TEXT,
                PRIMARY KEY (run_id, event_seq)
            );
            CREATE INDEX IF NOT EXISTS idx_trajectory_episode
                ON trajectory_event(episode_id, event_seq);
            CREATE INDEX IF NOT EXISTS idx_trajectory_task
                ON trajectory_event(task_id, event_seq);
        """)
        # 기존 DB 마이그레이션 — 구조화 스텝 원장 컬럼 (2026-08-14)
        try:
            conn.execute("ALTER TABLE episode_summary ADD COLUMN steps TEXT")
        except sqlite3.OperationalError:
            pass  # 이미 존재
        # 마이그레이션 — write_ledger 조인 키 (2026-08-21): 원장은 task 를 나르는데
        # episode 쪽에 받아줄 컬럼이 없어 "이 파일 왜 바뀌었나"가 시각창 추정 조인
        # (동시 실행에서 정확히 깨짐)뿐이었다.
        try:
            conn.execute("ALTER TABLE episode_log ADD COLUMN task_id TEXT")
        except sqlite3.OperationalError:
            pass  # 이미 존재
        for _t, _c in (("episode_log", "run_id"),
                       ("episode_log", "parent_run_id"),
                       ("episode_summary", "run_id")):
            try:
                conn.execute(f"ALTER TABLE {_t} ADD COLUMN {_c} TEXT")
            except sqlite3.OperationalError:
                pass
        # 마이그레이션 — 시험 격리 칸 (2026-08-22, B18-2): 시험 프로세스가 남긴 주행은
        # 몸의 삶이 아니다. 지우지 않고 **표식만 붙인다**(시험도 자기 행을 읽어야 하고,
        # 지운 기록은 되살릴 수 없다). NULL = 칸이 생기기 전의 행 = 실사용으로 읽는다.
        for _t in ("episode_log", "episode_summary"):
            try:
                conn.execute(f"ALTER TABLE {_t} ADD COLUMN source TEXT")
            except sqlite3.OperationalError:
                pass  # 이미 존재
        # 마이그레이션 — 행의 주인 (2026-08-23, ep1689): 고아 회수가 '시간 순서'로
        # 추정하던 것을 '주인의 생사'로 실측하게 하는 칸. NULL = 칸이 생기기 전의 행 =
        # 종전대로(무조건 회수) 읽는다 — 옛 행에 없는 사실을 지어내지 않는다.
        try:
            conn.execute("ALTER TABLE episode_log ADD COLUMN owner TEXT")
        except sqlite3.OperationalError:
            pass  # 이미 존재
        ensure_payload_guards(conn)
        if member:   # 회원 원장의 번호는 MEMBER_EPISODE_ID_BASE 부터
            conn.execute("INSERT INTO sqlite_sequence(name, seq) SELECT 'episode_log', ? WHERE NOT EXISTS "
                         "(SELECT 1 FROM sqlite_sequence WHERE name='episode_log')", (MEMBER_EPISODE_ID_BASE - 1,))
            conn.execute("UPDATE sqlite_sequence SET seq=? WHERE name='episode_log' AND seq<?",
                         (MEMBER_EPISODE_ID_BASE - 1, MEMBER_EPISODE_ID_BASE - 1))
        conn.commit()
        conn.close()
    except Exception as e:
        try:
            if EpisodeLogger._original_stdout:
                EpisodeLogger._original_stdout.write(f"[EpisodeLogger] 테이블 보장 실패: {e}\n")
        except Exception:
            pass


# ─── 끝을 못 본 턴의 회수 — 형제 모듈 episode_orphans (2026-09-06 분할, 1500줄 규칙) ──────
# 이름은 여기서 재수출한다(호출자·시험 표면 보존). 규칙·표식의 정본은 그 모듈.
from episode_orphans import (  # noqa: E402,F401
    ORPHAN_MARK, CUT_MARK, _CHILD_TRACE_FRESH_SEC, _episode_trajectory_trace, _trace_is_fresh,
    _orphan_trace_line, _process_stamp, _process_identity, _owner_is_alive,
    _arm_resweep, _sweep_orphan_episodes, close_cut_episodes,
)


# ─── 이 프로세스 안에서 지금 도는 턴 — 표식이 아니라 사실 ────────────────────────
# DB 의 ended_at 은 '기록'이고 이건 '현재'다. 다른 프로세스(제어자·점검 스크립트)가 /health 로 물어
# 살아 있는 턴을 확인한다 — 원장 한 벌에만 의존하면 그 한 벌이 틀렸을 때 물어볼 곳이 없다.
_live_lock = threading.Lock()
_live_episode_ids = set()


def live_episode_ids():
    """이 프로세스가 지금 열어 두고 있는 에피소드 id 목록(정렬)."""
    with _live_lock:
        return sorted(_live_episode_ids)


def _open_episode(started_at, agent, user_message, task_id="", run_id="",
                  parent_run_id="", member=False):
    """턴 **시작 시** 행을 먼저 만든다 (ended_at NULL). Returns: episode_id or None.

    ★왜 (2026-08-18): 옛 구현은 END 에서 단 한 번 INSERT 했다 — 그때까지 에피소드
    전체(시작 시각·사용자 메시지·로그 버퍼)가 **죽는 프로세스의 메모리에만** 있었다.
    그런데 backend 를 고치는 수리는 apply 가 부른 리로드로 자기 턴을 죽이므로
    end_episode 가 못 돌고 **행이 아예 안 생겼다** — 주행기록이 자기수정만 체계적으로
    빼먹었다(실측: task_sysai_06fa6e7f 는 3파일 수리에 성공했는데 episode_log 에 흔적 0).
    가장 결과가 큰 작업이 학습·감사에서 통째로 투명해지는 편향이다.

    ⇒ 기록은 위험한 행위 *뒤*가 아니라 *앞*에 남긴다. 죽어도 행은 남고,
    **ended_at 이 NULL 인 것 자체가 "이 턴은 끝을 못 봤다"는 신호**가 된다.
    (오늘 세 번째 같은 원칙: 죽음을 넘어야 하는 단계를 죽는 쪽에 두지 말 것.)
    """
    try:
        conn = _db_for(member=member)
        cur = conn.execute(
            """INSERT INTO episode_log
               (started_at, ended_at, agent, user_message, log, total_ms, task_id,
                run_id, parent_run_id, source, owner)
               VALUES (?, NULL, ?, ?, '', NULL, ?, ?, ?, ?, ?)""",
            (started_at.isoformat() if started_at else datetime.now().isoformat(),
             agent, user_message, task_id or "", run_id or "", parent_run_id or "",
             _episode_source(), _process_identity()),
        )
        eid = cur.lastrowid
        conn.commit()
        conn.close()
        if eid:
            with _live_lock:
                _live_episode_ids.add(eid)
        return eid
    except Exception as e:
        try:
            if EpisodeLogger._original_stdout:
                EpisodeLogger._original_stdout.write(f"[EpisodeLogger] 행 개설 실패(계속 진행): {e}\n")
        except Exception:
            pass
        return None


def _close_episode(episode_id, started_at, agent, user_message, log_text, total_ms,
                   task_id="", run_id="", parent_run_id="", member=False):
    """턴 종료 — 개설된 행을 갱신한다. 행이 없으면(개설 실패·옛 경로) INSERT 폴백.

    task_id 는 늦은 캡처분을 반영하되 빈 값으로 개설분을 덮지 않는다(COALESCE·NULLIF)."""
    if episode_id:
        with _live_lock:
            _live_episode_ids.discard(episode_id)
        try:
            conn = _db_for(member=member)
            conn.execute(
                """UPDATE episode_log SET ended_at = ?, log = ?, total_ms = ?, user_message = ?,
                          task_id = COALESCE(NULLIF(?, ''), task_id)
                   WHERE id = ?""",
                (datetime.now().isoformat(), log_text, total_ms, user_message,
                 task_id or "", episode_id),
            )
            conn.commit()
            conn.close()
            return episode_id
        except Exception:
            pass          # 갱신 실패 시 아래 INSERT 폴백으로 데이터라도 남긴다
    return _save_episode(started_at, agent, user_message, log_text, total_ms, task_id,
                         run_id, parent_run_id, member=member)


def _save_episode(started_at, agent, user_message, log_text, total_ms, task_id="",
                  run_id="", parent_run_id="", member=False):
    """에피소드 전체 로그를 DB에 INSERT (폴백 경로). Returns: episode_id"""
    try:
        conn = _db_for(member=member)
        cursor = conn.execute(
            """INSERT INTO episode_log
               (started_at, ended_at, agent, user_message, log, total_ms, task_id,
                run_id, parent_run_id, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                started_at.isoformat() if started_at else datetime.now().isoformat(),
                datetime.now().isoformat(),
                agent,
                user_message,
                log_text,
                total_ms,
                task_id or "",
                run_id or trajectory_run_id(task_id),
                parent_run_id or "",
                _episode_source(),
            )
        )
        episode_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return episode_id
    except Exception as e:
        try:
            if EpisodeLogger._original_stdout:
                EpisodeLogger._original_stdout.write(f"[EpisodeLogger] DB 저장 실패: {e}\n")
        except Exception:
            pass
        return None


def _extract_and_save_summary(episode_id, started_at, agent, user_message, log_text, total_ms,
                              steps=None, run_id=""):
    """요약 지표 추출·저장. 실행 라운드는 구조화 스텝 원장(steps)이 1차 소스 —
    정규식 회수는 원장이 빈 경우(claude_code 아웃오브프로세스 등)의 폴백."""

    # 무의식 판정 추출
    # - 분류 마커: [무의식] / [시스템AI 무의식] (분류: EXECUTE|THINK|SESSION_RESET)
    # - Reflex 마커: [연상→실행] / [시스템AI 연상→실행] (Reflex EXECUTE)
    #   Reflex는 무의식 모델을 거치지 않아 로그 마커가 다름.
    unconscious_decision = None
    unc_match = re.search(
        r'\[(?:시스템AI\s*)?(?:무의식|연상→실행)\] (?:Reflex\s+(EXECUTE)|분류:\s*(\w+))',
        log_text,
    )
    if unc_match:
        unconscious_decision = unc_match.group(1) or unc_match.group(2)

    # 의식 소요시간 — ①구조화 원장(프로바이더 무관) ②산문 폴백(옛 로그).
    # 옛 정규식은 `latency=` 하나만 봤다. 그건 Gemini 산문 방언이라 2026-07-12 프로바이더
    # 전환과 함께 조용히 끊겼고(그 뒤 THINK 턴 161건 전부 NULL, x-ray 의 avg_consciousness_ms
    # 는 두 달 내내 None), "의식이 느린가"를 물어도 답할 수치가 없었다. execution_rounds 가
    # 2026-08-14 에 이미 같은 병으로 수리된 자리 — 처방도 같다: 원장이 1차, 산문은 폴백.
    consciousness_ms = None
    usage_steps = [s for s in (steps or [])
                   if s.get("event") == "usage" and s.get("role") == "consciousness"]
    if usage_steps:
        # 의식은 원샷이지만 빈 응답 재시도가 붙을 수 있다 — 턴이 실제로 기다린 총합.
        consciousness_ms = sum(int(s.get("latency_ms") or 0) for s in usage_steps)
    else:
        cons_match = re.search(
            r'\[ConsciousnessAgent\] AI 호출 시작.*?\[ConsciousnessAgent\] AI 응답 수신',
            log_text, re.DOTALL)
        if cons_match:
            consciousness_ms = _latency_from_prose(cons_match.group(0))

    # 실행 라운드 수 — ①구조화 원장(프로바이더 무관) ②정규식 폴백(옛 로그·원장 없는 몸).
    # 옛 정규식은 [Gemini] 하드코딩이라 프로바이더 전환만으로 관측이 끊겼었다(2026-08-14
    # 실측: 최근 200 에피소드 0건). 폴백은 프로바이더 이름 무관 패턴으로 넓힌다.
    execution_rounds = None
    steps_json = None
    # ★원샷(무의식·의식·평가 등 oneshot:*/consciousness) 라운드는 execution_rounds 에서
    # 제외 — 항상 round 1 이라, 실행 루프가 원장 밖인 턴(claude_code)에서 이 값이
    # "실행 1라운드"를 사칭한다(2026-08-15 라이브 실측). 그런 턴은 폴백 정규식도 못
    # 잡아 NULL = 관측 불가의 정직한 표시가 된다. forage 등 표면 역할의 루프는 그
    # 표면의 실행이므로 포함.
    round_steps = [s for s in (steps or []) if s.get("event") == "round"
                   and not str(s.get("role") or "").startswith(("oneshot:", "consciousness"))]
    if steps:
        try:
            steps_json = json.dumps(steps, ensure_ascii=False)
        except Exception:
            steps_json = None
    if round_steps:
        from model_call_context import count_execution_rounds
        execution_rounds = count_execution_rounds(round_steps)
    elif not steps:
        # 폴백 정규식은 **원장 자체가 없을 때만**(옛 에피소드·미계장 몸). 원장이 있는데
        # 실행 라운드가 0이면 그 자체가 "관측 불가"라는 사실 = NULL 유지.
        # ★4라운드 감사 실측: 원장 분기에서 걷어낸 원샷 사칭이, round_steps 가 빈
        # claude_code 턴에서 폴백 정규식이 원샷 라운드 print([DeepSeek] 라운드 1/30
        # 시작 (role=oneshot:...))를 잡아 되살아났다. 폴백을 정규식으로 더 조이는 건
        # print 포맷 재결박이라 기각 — 원장 유무로 가른다.
        round_matches = re.findall(r'\[\w+\] 라운드 (\d+)/\d+ 시작', log_text)
        # 메인 실행의 라운드 (의식/무의식/평가 라운드는 별도이므로 최대값)
        if round_matches:
            execution_rounds = max(int(r) for r in round_matches)

    evaluation_result = _final_evaluation_result(log_text)

    try:
        conn = _db_for(episode_id)
        conn.execute(
            """INSERT INTO episode_summary
               (episode_id, started_at, agent, user_message,
                unconscious_decision, consciousness_ms,
                execution_rounds, total_ms, evaluation_result, steps, run_id, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                episode_id,
                started_at.isoformat() if started_at else None,
                agent,
                user_message,
                unconscious_decision,
                consciousness_ms,
                execution_rounds,
                total_ms,
                evaluation_result,
                steps_json,
                run_id or trajectory_run_id(""),
                _episode_source(),
            )
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


# 산문 지연 방언 — 프로바이더마다 제 포맷으로 찍는다. 새 로그는 usage 스텝 원장을
# 쓰므로 이 표는 **옛 로그 재요약 전용**이다. 새 방언을 여기 늘리지 말 것: 늘려야 한다면
# 그 프로바이더가 record_usage 를 안 지나간다는 뜻이고, 고칠 자리는 그쪽이다.
_PROSE_LATENCY_DIALECTS = (
    r'지연=(\d+)ms',            # providers/base.record_usage 표준 한 줄
    r'latency=(\d+)ms',         # 옛 Gemini/Anthropic/Ollama 최종응답 줄
    r'result (\d+)ms in=',      # claude_code CLI 결과 줄
)


def _latency_from_prose(text):
    """옛 로그 구간에서 모델 지연(ms)을 방언 무관으로 뽑는다. 못 찾으면 None."""
    for pat in _PROSE_LATENCY_DIALECTS:
        m = re.search(pat, text)
        if m:
            return int(m.group(1))
    return None


def _final_evaluation_result(log_text):
    """평가 루프의 최종 판정을 읽는다. 산문 응답이 아니라 라운드 마커가 1차 원장이다."""
    final = re.findall(r'\[(?:GoalEval|RepairCheck)\] 최종 판정: (ACHIEVED|NOT_ACHIEVED|UNKNOWN|PENDING_APPLY|PENDING_REVIEW|PENDING_EXECUTION)\b', log_text)
    if final:
        return final[-1]
    supervisor = re.findall(r'\[ConsciousSupervisor\] 최종 판정: (APPROVED|REWORK|UNKNOWN)\b', log_text)
    if supervisor:
        return {"APPROVED": "ACHIEVED", "REWORK": "NOT_ACHIEVED", "UNKNOWN": "UNKNOWN"}[supervisor[-1]]
    rounds = re.findall(
        r'\[GoalEval\]\s*라운드\s+\d+(?:/\d+)?\s*:\s*(ACHIEVED|NOT_ACHIEVED)\b',
        log_text,
    )
    if rounds:
        return rounds[-1]
    # 구버전 단일 라운드 로그 호환. 응답 앞에 Markdown 산문이 끼면 판정으로 추측하지 않는다.
    responses = re.findall(
        r'\[GoalEval\].*?평가 응답:\s*(ACHIEVED|NOT_ACHIEVED)\b',
        log_text,
    )
    return responses[-1] if responses else None


def _cleanup_old_episodes(keep_id=None):
    """episode_log에서 MAX_EPISODES 개 초과 시 오래된 것 삭제 (episode_summary는 유지)

    ★삭제 순서는 시험분 먼저(B18-2, 2026-08-22): 그 칸은 몸이 자기 삶을 되짚는 창인데
    시험 프로세스의 주행이 같은 칸을 먹으면 **실사용 주행이 그만큼 일찍 창 밖으로
    밀려난다**(실측: 창 999건 중 36건이 시험 유래). 표식이 있으니 순서만 바꾸면 된다 —
    같은 출처 안에서는 종전대로 오래된 것부터.

    ★keep_id — **턴은 자기 기록을 자기가 지우지 않는다** (2026-08-23 수리).
    `id ASC` 는 실사용 행에겐 그 자체로 보호였다(방금 쓴 행이 언제나 가장 새 행이라 축출
    후보의 반대편 끝에 선다). 그런데 B18-2 가 앞에 세운 출처 키가 그 보호를 **시험 행에서만**
    무력화했다 — 원장에 시험 행이 그것 하나뿐이면 '가장 오래된 시험 행' = 방금 쓴 행이다.
    실측(상한 초과 상태): `_finalize` 가 행을 닫고 요약까지 쓴 직후 자기가 부른 이 정리가
    그 행을 지웠고, 그래서 B18-2 가드가 원장 적재량에 따라 통과·실패를 오갔다
    (주변 상태로 답이 바뀌는 가드는 신뢰할 수 없다 — 거짓 초록의 사촌).
    보호는 정렬이 아니라 **후보 집합**에서 한다: 방금 쓴 행을 후보에서 빼고 그 다음 것을
    지우므로 상한은 정확히 지켜지고(한 칸 덜 지우는 미봉책 아님), 규칙은 출처와 무관하다.
    """
    try:
        conn = _db_for(keep_id)
        count = conn.execute("SELECT COUNT(*) FROM episode_log").fetchone()[0]
        if count > MAX_EPISODES:
            delete_count = count - MAX_EPISODES
            doomed = conn.execute(
                "SELECT id FROM episode_log WHERE ? IS NULL OR id <> ? "
                "ORDER BY CASE WHEN COALESCE(source, 'usage') IN ('test', 'training') THEN 0 ELSE 1 END, id ASC "
                "LIMIT ?", (keep_id, keep_id, delete_count)).fetchall()
            doomed_ids = [r[0] for r in doomed]
            conn.execute(
                "DELETE FROM episode_log WHERE id IN ("
                "  SELECT id FROM episode_log"
                "  WHERE ? IS NULL OR id <> ?"
                "  ORDER BY CASE WHEN COALESCE(source, 'usage') IN ('test', 'training') THEN 0 ELSE 1 END, id ASC"
                "  LIMIT ?)",
                (keep_id, keep_id, delete_count)
            )
            if doomed_ids:
                marks = ",".join("?" * len(doomed_ids))
                conn.execute(f"DELETE FROM trajectory_event WHERE episode_id IN ({marks})",
                             doomed_ids)
            conn.commit()
        conn.close()
    except Exception:
        pass


# ============ 조회 함수 ============

# 읽는 쪽의 기본값 — 실사용 주행만. NULL(칸 생기기 전 행)은 실사용으로 읽는다.
USAGE_ONLY = "COALESCE(source, 'usage') NOT IN ('test', 'training')"


def get_episode_list(limit: int = 20, include_test: bool = False, member: bool = False):
    """최근 에피소드 목록 반환 (기본=실사용만, include_test 로 시험분 포함). member=True 면 회원 원장."""
    try:
        conn = _read_db(MEMBER_EPISODE_ID_BASE if member else None)
        rows = conn.execute(
            f"""SELECT id, started_at, ended_at, agent,
                      SUBSTR(user_message, 1, 100) as user_message, total_ms, source
               FROM episode_log
               {'' if include_test else 'WHERE ' + USAGE_ONLY}
               ORDER BY id DESC LIMIT ?""",
            (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


def get_episode_journal(limit: int = 30, include_test: bool = False, *,
                        completed_only: bool = False):
    """주행기록계 — 분석 가능한(전체 로그 보존) 에피소드를 요약 지표와 함께 반환.

    episode_log(전체 로그, 최근 MAX_EPISODES 개 cap) LEFT JOIN episode_summary(지표, 영구)로
    각 주행의 시간·에이전트·요청·판단·평가결과·라운드·소요를 한 줄에 담는다.
    분석 스위치가 쓰는 목록이라 log 가 남아있는 episode_log 기준(요약만 남은 옛 주행 제외).
    completed_only는 LIMIT 전에 종료 행만 고른다. 종료는 목표 달성 판정이 아니다.
    """
    conn = None
    try:
        conn = _read_db()
        filters = [] if include_test else [USAGE_ONLY.replace('source', 'e.source')]
        if completed_only:
            filters.append("e.ended_at IS NOT NULL")
        rows = conn.execute(
            f"""SELECT e.id, e.run_id, e.started_at, e.ended_at, e.agent,
                      SUBSTR(e.user_message, 1, 120) as user_message,
                      e.total_ms,
                      s.unconscious_decision,
                      s.execution_rounds, s.evaluation_result
               FROM episode_log e
               LEFT JOIN episode_summary s ON s.episode_id = e.id
               {'WHERE ' + ' AND '.join(filters) if filters else ''}
               ORDER BY e.id DESC LIMIT ?""",
            (limit,)
        ).fetchall()
        items = [dict(r) for r in rows]
        if items:
            from model_call_context import count_execution_rounds
            marks = ",".join("?" for _ in items)
            # 목록은 실사용 에피소드만 고르지만, 선택된 주행 안에서 수행한 훈련도
            # 실제 호출이다. 전역 실사용 통계의 training 제외를 여기 적용하면 0회로 왜곡된다.
            calls = conn.execute(
                f"""SELECT episode_id,
                    SUM(CASE WHEN kind='supervision.tool.started'
                        AND json_extract(data, '$.name')='execute_ibl' THEN 1 ELSE 0 END) attempts,
                    SUM(kind='ibl.started') starts,
                    SUM(kind='ibl.started' AND COALESCE(json_extract(data, '$.code_chars'), 1)>0) coded,
                    SUM(CASE WHEN kind='ibl.started' THEN COALESCE(json_extract(data, '$.action_count'), 0) END) actions
                    FROM trajectory_event WHERE episode_id IN ({marks})
                    AND kind IN ('supervision.tool.started', 'ibl.started') AND json_valid(data)
                    {'' if include_test else "AND COALESCE(source, 'usage') != 'test'"}
                    GROUP BY episode_id""", [item["id"] for item in items]).fetchall()
            # IBL 실행 = 코드를 실은 호출(설명 조회·결과 읽기 제외) + 엔진 진입 전 거절된 시도. 액션 = 쓴 어휘 수.
            counts = {r["episode_id"]: r["coded"] + max(r["attempts"] - r["starts"], 0) for r in calls}
            acts = {r["episode_id"]: r["actions"] for r in calls}
            rounds = {}
            for row in conn.execute(
                f"SELECT episode_id,data FROM trajectory_event WHERE episode_id IN ({marks}) "
                "AND kind='model.round' "
                + ("" if include_test else "AND COALESCE(source,'usage') NOT IN ('test', 'training') ")
                + "ORDER BY rowid", [item["id"] for item in items]):
                try:
                    step = json.loads(row["data"])
                except (ValueError, TypeError):
                    continue
                if not isinstance(step, dict):
                    continue
                rounds.setdefault(row["episode_id"], []).append({**step, "event": "round"})
            for item in items:
                item["is_running"] = item["ended_at"] is None
                item["ibl_calls"] = counts.get(item["id"])
                item["ibl_actions"] = acts.get(item["id"])
                observed = count_execution_rounds(rounds.get(item["id"], []))
                if observed:
                    # 진행 중에는 요약이 없다. 완료분도 실제 원장이 있으면 누락된 요약을 보완한다.
                    item["execution_rounds"] = max(item["execution_rounds"] or 0, observed)
        # 최종 전달 이후의 두 판정만 투영한다. 구기록의 검수 승인을 목표 성공으로 바꾸지 않는다.
        outcomes = {}
        if items:
            marks = ",".join("?" for _ in items)
            for row in conn.execute(
                    f"SELECT episode_id,data FROM trajectory_event WHERE episode_id IN ({marks}) "
                    "AND kind='validation.completed' AND json_valid(data) "
                    "AND json_extract(data,'$.final')=1 "
                    + ("" if include_test else "AND COALESCE(source,'usage') NOT IN ('test','training') ")
                    + "ORDER BY rowid", [item["id"] for item in items]):
                outcomes[row["episode_id"]] = json.loads(row["data"])
        for item in items:
            outcome = outcomes.get(item["id"], {})
            item["review_status"] = outcome.get("review_status")
            item["goal_status"] = outcome.get("goal_status", "UNKNOWN")
        return items
    finally:
        if conn is not None:
            conn.close()


def get_episode_detail(episode_id: int):
    """특정 에피소드의 전체 로그 반환"""
    try:
        conn = _read_db(episode_id)
        row = conn.execute(
            "SELECT * FROM episode_log WHERE id = ?", (episode_id,)
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception:
        return None


def get_trajectory(run_id: str = "", episode_id: int = None,
                   include_test: bool = False):
    """한 run/episode 의 시간순 핵심 사건. 기본은 실사용만(시험은 삶이 아니다)."""
    if not run_id and episode_id is None:
        return []
    try:
        conn = _read_db(None if run_id else episode_id)
        if run_id:
            rows = conn.execute(
                "SELECT * FROM trajectory_event WHERE run_id=?"
                + ("" if include_test else " AND COALESCE(source, 'usage') NOT IN ('test', 'training')")
                + " ORDER BY event_seq",
                (run_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM trajectory_event WHERE episode_id=?"
                + ("" if include_test else " AND COALESCE(source, 'usage') NOT IN ('test', 'training')")
                + " ORDER BY event_seq",
                (episode_id,)).fetchall()
        conn.close()
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["data"] = json.loads(item.get("data") or "{}")
            except ValueError:
                pass
            out.append(item)
        return out
    except Exception:
        return []


def get_episode_summaries(limit: int = 50, include_test: bool = False):
    """에피소드 요약 지표 목록 (영구 보존분)"""
    try:
        conn = _read_db()
        rows = conn.execute(
            f"""SELECT * FROM episode_summary
                {'' if include_test else 'WHERE ' + USAGE_ONLY}
                ORDER BY id DESC LIMIT ?""",
            (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


def get_cognitive_trends(days: int = 7) -> dict:
    """최근 N일 vs 이전 N일 인지 품질 추세 비교 (순수 SQL, AI 비용 0)

    Returns:
        {
            "period": {"recent_days": 7, "compare_days": 7},
            "recent": { episode_count, execute_ratio, avg_execution_rounds, ... },
            "previous": { ... },
            "trends": { speed, efficiency }
        }
    """
    now = datetime.now()
    recent_start = (now - timedelta(days=days)).isoformat()
    previous_start = (now - timedelta(days=days * 2)).isoformat()
    recent_end = now.isoformat()
    previous_end = recent_start

    def _aggregate(conn, start, end):
        row = conn.execute("""
            SELECT
                COUNT(*) as cnt,
                AVG(execution_rounds) as avg_rounds,
                AVG(total_ms) as avg_ms
            FROM episode_summary
            WHERE started_at >= ? AND started_at < ?
              AND COALESCE(source, 'usage') NOT IN ('test', 'training')
        """, (start, end)).fetchone()

        # EXECUTE 비율
        unc_row = conn.execute("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN unconscious_decision = 'EXECUTE' THEN 1 ELSE 0 END) as exec_count
            FROM episode_summary
            WHERE started_at >= ? AND started_at < ?
              AND COALESCE(source, 'usage') NOT IN ('test', 'training')
              AND unconscious_decision IS NOT NULL
        """, (start, end)).fetchone()

        # 원래 목표의 달성률. 예전 응답 승인 요약은 목표 관측이 아니다.
        eval_row = conn.execute("""
            SELECT
                COUNT(*) as total,
                SUM(json_extract(t.data, '$.goal_status') = 'ACHIEVED') as achieved
            FROM trajectory_event t JOIN episode_summary s ON s.episode_id=t.episode_id
            WHERE s.started_at >= ? AND s.started_at < ?
              AND COALESCE(s.source, 'usage') NOT IN ('test', 'training')
              AND t.rowid = (SELECT MAX(v.rowid) FROM trajectory_event v
                  WHERE v.episode_id=t.episode_id AND v.kind='validation.completed'
                  AND json_valid(v.data) AND json_extract(v.data,'$.final')=1
                  AND COALESCE(v.source,'usage') NOT IN ('test','training'))
              AND json_extract(t.data,'$.goal_status') IN ('ACHIEVED','NOT_ACHIEVED')
        """, (start, end)).fetchone()

        cnt = row["cnt"] or 0
        unc_total = unc_row["total"] or 0
        eval_total = eval_row["total"] or 0

        return {
            "episode_count": cnt,
            "execute_ratio": round(unc_row["exec_count"] / unc_total, 3) if unc_total > 0 else None,
            "avg_execution_rounds": round(row["avg_rounds"], 2) if row["avg_rounds"] else None,
            "avg_total_ms": round(row["avg_ms"]) if row["avg_ms"] else None,
            "evaluation_achieved_ratio": round(eval_row["achieved"] / eval_total, 3) if eval_total > 0 else None,
        }

    MIN_DATA = 3  # 추세 판정에 필요한 최소 에피소드 수

    def _judge_trend(recent_val, previous_val, higher_is_better=True, threshold=0.10):
        """두 값 비교 → improving/stable/declining/insufficient_data"""
        if recent_val is None or previous_val is None:
            return "insufficient_data"
        if previous_val == 0:
            return "stable" if recent_val == 0 else "improving"
        ratio = (recent_val - previous_val) / abs(previous_val)
        if higher_is_better:
            if ratio > threshold:
                return "improving"
            elif ratio < -threshold:
                return "declining"
        else:
            if ratio < -threshold:
                return "improving"
            elif ratio > threshold:
                return "declining"
        return "stable"

    try:
        conn = _read_db()
        recent = _aggregate(conn, recent_start, recent_end)
        previous = _aggregate(conn, previous_start, previous_end)
        conn.close()
    except Exception:
        return {
            "period": {"recent_days": days, "compare_days": days},
            "recent": {"episode_count": 0},
            "previous": {"episode_count": 0},
            "trends": {},
        }

    # 데이터 부족 시 추세 판정 스킵
    if recent["episode_count"] < MIN_DATA or previous["episode_count"] < MIN_DATA:
        trends = {
            "speed": "insufficient_data",
            "efficiency": "insufficient_data",
        }
    else:
        trends = {
            "speed": _judge_trend(recent["avg_total_ms"], previous["avg_total_ms"], higher_is_better=False),
            "efficiency": _judge_trend(recent["avg_execution_rounds"], previous["avg_execution_rounds"], higher_is_better=False),
        }

    return {
        "period": {"recent_days": days, "compare_days": days},
        "recent": recent,
        "previous": previous,
        "trends": trends,
    }

# Strict read-only owner API, split to respect the 1500-line module limit.
from episode_trace_reader import (  # noqa: E402,F401
    read_episode_identity, read_trajectory_page, read_episode_text, read_trace_store_links,
)
