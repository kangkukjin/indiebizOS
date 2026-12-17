"""
api.py - IndieBiz OS Core API Server
최소 시스템: FastAPI + 시스템 AI + 기본 도구
"""

import os
import sys
import json
import time as _boot_time
from pathlib import Path

# 모든 데스크탑 실행 입구는 import 부작용 전에 외부 제어자로 합류한다.
_managed_entry = False
if os.environ.get("INDIEBIZ_MANAGED_WORKER") == "1":
    try:
        _generation = os.environ["INDIEBIZ_RUNTIME_GENERATION"]
        _receipt_path = (Path(os.environ["INDIEBIZ_BASE_PATH"]) / "data/restart_control/workers"
                         / (_generation + ".json"))
        _receipt = json.loads(_receipt_path.read_text(encoding="utf-8"))
        _managed_entry = _receipt.get("pid") == os.getpid() and _receipt.get("nonce") == _generation
    except (OSError, ValueError, KeyError):
        pass
if __name__ == "__main__" and not _managed_entry:
    sys.path.insert(0, str(Path(__file__).parent))
    import boot_paths
    from control_launcher import launch as _launch_controller
    raise SystemExit(_launch_controller(code_root=Path(__file__).parent.parent, argv=sys.argv[1:]))
# 자식 도구가 api.py를 실행하면 제어 요청으로 돌아오게 한다. 기동 허가는 1회용이다.
os.environ.pop("INDIEBIZ_MANAGED_WORKER", None)

# 부팅 프로파일 기준점 — 아래 무거운 임포트들보다 먼저 심어야 "임포트에 몇 초"가 보인다.
# boot_status 원장의 각 entry 에 elapsed(기동 후 경과초)로 붙는다(/world-pulse/health).
_PROC_T0 = _boot_time.monotonic()

# Windows 인코딩 문제 해결 (한글 등 비-ASCII 문자 처리)
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except AttributeError:
        pass  # Python 3.6 이하
    os.environ.setdefault('PYTHONIOENCODING', 'utf-8')

# PATH 환경변수 보강 (ADB 등 외부 도구 접근용)
if sys.platform != "win32":
    _extra_paths = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        os.path.expanduser("~/Library/Android/sdk/platform-tools"),
    ]
else:
    _extra_paths = [
        os.path.expanduser("~\\AppData\\Local\\Android\\Sdk\\platform-tools"),
    ]
for _p in _extra_paths:
    if os.path.exists(_p) and _p not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _p + os.pathsep + os.environ.get("PATH", "")

from datetime import datetime
from contextlib import asynccontextmanager, nullcontext

# .env 파일 로드 (python-dotenv)
from dotenv import load_dotenv
_base_for_env = Path(os.environ.get("INDIEBIZ_BASE_PATH", str(Path(__file__).parent.parent)))
load_dotenv(_base_for_env / ".env")
# 개발 모드에서는 기존 위치의 .env도 로드 시도
load_dotenv(Path(__file__).parent.parent / ".env")

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# 경로 설정
BACKEND_PATH = Path(__file__).parent
# 프로덕션에서는 Electron이 INDIEBIZ_BASE_PATH를 사용자 데이터 폴더로 지정
# 개발 모드에서는 기존처럼 backend의 상위 폴더 사용
BASE_PATH = Path(os.environ.get("INDIEBIZ_BASE_PATH", str(BACKEND_PATH.parent)))
# 셸 표면(가이드 run_command·등록 스크립트·자식 프로세스)이 같은 기준을 보게 env 로 수출한다 —
# IBL 경로 값의 `~workspace/` 와 셸의 `$INDIEBIZ_BASE_PATH` 는 같은 것(get_base_path)을 가리킨다.
os.environ.setdefault("INDIEBIZ_BASE_PATH", str(BASE_PATH))
DATA_PATH = BASE_PATH / "data"
DATA_PATH.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(BACKEND_PATH))
# 층 디렉토리(base/datastore/ibl/cognition/services/surface)를 sys.path 에 —
# 모듈 이름은 평면 유지, 물리 위치만 층 (2026-08-05 ⑦ 물리 이동). backend 삽입 직후여야 한다.
import boot_paths  # noqa: E402,F401 — import 자체가 설치

# 윈도우 임베디드 파이썬의 mimetypes 구멍 보강 (.md 등 — 없으면 문서가 다운로드로 열림).
# ★반드시 sys.path.insert 뒤에: 임베디드 파이썬(_pth isolated)은 스크립트 폴더를
# sys.path 에 자동으로 넣지 않아, 이 줄보다 앞에 두면 backend 모듈을 못 찾고 죽는다
# (맥 표준 파이썬만 sys.path[0]=스크립트 폴더라 통과 — v1.3.6 윈도우 기동 실패의 원인).
import mime_compat  # noqa: F401, E402  (임포트 = 전역 레지스트리 보강)

# ── 유령 워커 봉인 ① 고아 감시 (2026-08-28) ──────────────────────────────────
# uvicorn reload 워커는 multiprocessing spawn 자식이다. 부모(리로더)가 어떤 이유로든
# 죽으면 워커는 :8765 를 문 채 고아(ppid=1)로 살아남는데, argv 가 "… spawn_main …"이라
# start.sh 의 pkill 패턴("… api.py")에 안 잡힌다 — 07-19(리로드 누적)·08-28(재기동 절차
# 중 발견, 부모는 이미 죽어 있었다) 두 번 실측된 부류. 부모 sentinel 을 join 으로
# 지켜보다(이벤트 구동 — 폴링·os.kill 생존질문 아님, 3 OS 동일) 부모가 죽으면 그 즉시
# 따라 죽는다. 리로더 자신·프로덕션 직기동은 parent_process()=None 이라 설치되지 않고,
# 정상 리로드는 부모가 살아 있으므로 발화하지 않는다(옛 워커는 부모가 직접 죽인다).
import multiprocessing as _mp  # noqa: E402
_parent_proc = _mp.parent_process()
if _parent_proc is not None:
    import threading as _threading  # noqa: E402

    def _die_with_parent():
        _parent_proc.join()          # 부모 종료까지 블록
        print("[worker] 부모(리로더) 사망 감지 — 고아 생존 금지, 즉시 종료", flush=True)
        os._exit(1)

    _threading.Thread(target=_die_with_parent, daemon=True,
                      name="parent-death-watch").start()
import runtime_work
_legacy_runtime = False
if _parent_proc is not None and not os.environ.get("INDIEBIZ_RUNTIME_GENERATION"):
    from runtime_legacy import register as register_legacy_runtime
    register_legacy_runtime(BASE_PATH, BACKEND_PATH.parent, _parent_proc.pid)
    _legacy_runtime = True
if os.environ.get("INDIEBIZ_RUNTIME_GENERATION") and runtime_work.registry() is None:
    runtime_work.install(os.environ["INDIEBIZ_RUNTIME_GENERATION"])
    runtime_work.install_worker_tracking()
    if _legacy_runtime:
        runtime_work.registry().gate("ACTIVE")
import boot_status  # 부팅 서브시스템 성패 원장 (관측 — /world-pulse/health 가 노출)

# 매니저 임포트
from project_manager import ProjectManager
from switch_manager import SwitchManager


# ============ 앱 초기화 ============

# ── IBL MCP over HTTP (additive) ────────────────────────────────────────────
# 문제: 내부 claude_code 에이전트의 IBL 도구(mcp__indiebizos__execute_ibl)가 stdio MCP 서버
#   (mcp_server.py)를 매 호출 새로 spawn → python 콜드스타트 + 핸드셰이크 완료 전 첫 호출이
#   나가는 연결 레이스로 "No such tool available" 이 반복됐다(풀네임 에러가 그 증거).
# 해법: 백엔드가 상시 떠 있으니, 같은 MCP 도구를 warm HTTP 엔드포인트(/mcp)로도 노출 → 콜드스타트
#   핸드셰이크가 사라져 레이스가 구조적으로 제거된다. ★기존 stdio 경로(claude_code_mcp.json)는
#   그대로 둔다 — 이건 additive. config 교체·실기 검증은 별도 단계(회귀 0).
_ibl_mcp = None
_ibl_mcp_app = None
try:
    _repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)
    from mcp_server import mcp as _ibl_mcp  # execute_ibl · read_guide 툴 등록됨(run() 은 __main__ 가드라 미실행)
    _ibl_mcp.settings.streamable_http_path = "/"   # 마운트 prefix(/mcp)와 합쳐 최종 경로 = /mcp
    # DNS 리바인딩 방어는 ON 유지(★터널·외부 Host 로 /mcp 무단 IBL 실행 차단) + 로컬 claude CLI 만 허용.
    # allowed_hosts 가 비면 localhost 조차 421 로 거부되므로 반드시 명시.
    from mcp.server.transport_security import TransportSecuritySettings as _TSS
    _local_hosts = ["localhost", "localhost:8765", "127.0.0.1", "127.0.0.1:8765"]
    _ibl_mcp.settings.transport_security = _TSS(
        allowed_hosts=_local_hosts,
        allowed_origins=[f"http://{h}" for h in _local_hosts],
    )
    _ibl_mcp_app = _ibl_mcp.streamable_http_app()   # 이 호출이 session_manager 를 초기화한다(위 설정 반영)
    print("[MCP-HTTP] /mcp 마운트 준비 완료 (additive — stdio 경로 병행, localhost 전용)")
except Exception as _e:
    print(f"[MCP-HTTP] 마운트 준비 실패 (무시, stdio 경로는 유지): {_e}")
    _ibl_mcp = None
    _ibl_mcp_app = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """앱 시작/종료 시 실행"""

    import asyncio
    import runtime_work
    runtime_work.install_task_factory(asyncio.get_running_loop())
    from function_store import catalog
    catalog()  # 저장 형식은 서비스 시작 전에 검증한다. 이관은 설치 작업의 책임이다.

    # 부팅 프로파일: 여기 도달 = 모듈 임포트 전부 끝. 이후 각 boot_status.record 의
    # elapsed 가 단계별 소요를 말한다(느린 부팅 신고는 이 원장을 읽는 것으로 시작).
    boot_status.set_process_start(_PROC_T0)
    boot_status.record("import", True,
                       detail=f"모듈 임포트 {_boot_time.monotonic() - _PROC_T0:.1f}s")

    # /ping은 모든 include_router 뒤에 등록된다. 공개 역방향 경로 조회로
    # FastAPI의 지연 경로·인자 구성을 수신 전에 마친다. 핸들러는 실행하지 않는다.
    app.url_path_for("ping")
    boot_status.record("routes", True)

    # 번들 런타임 PATH 설정 (내장 Python의 Scripts/site-packages를 PATH/sys.path에 등록)
    # → subprocess에서 yt-dlp 등 pip CLI 도구를 찾을 수 있고, import도 정상 동작
    from runtime_utils import setup_bundled_runtime_paths
    setup_bundled_runtime_paths()

    # playwright 브라우저 정합 — 어긋날 때만 한 줄 말한다(정상이면 침묵).
    # 파일 읽기뿐이라 부팅 비용 ~0. 이게 없으면 슬라이드·강의영상·글자얹기·
    # browser-action 의 죽음이 '쓸 때'까지 안 보인다(2026-08-15 실측: 빌드 1228↔1234).
    # 12시간 순찰(__static__/playwright_browsers)이 같은 검사기로 기록까지 남긴다.
    try:
        from runtime_utils import check_playwright_browsers
        _pw = check_playwright_browsers()
        if not _pw.get("ok"):
            print(f"[Runtime] ⚠ playwright 브라우저 불일치 — {_pw.get('note')}")
    except Exception as _e:
        print(f"[Runtime] playwright 브라우저 점검 생략: {_e}")

    # 몸 독립 부팅 배선 — 에피소드 로거 등(맥·폰·미래 몸 공통). boot_common 한 곳에서
    # 켜므로 새 몸의 진입점을 만들 때 베끼다 빠뜨릴 수 없다(헌법1조: 몸 독립은 공유 배선,
    # 몸 종속만 각 진입점이 profile 게이트로 명시 분기). 폰은 phone_api.serve() 가 같이 호출.
    try:
        from boot_common import wire_local_subsystems
        wire_local_subsystems(profile="mac", defer_catalog_updates=True)  # eventloop-ok: 부팅 1회(서비스 시작 전), 요청 경로 아님
        boot_status.record("boot", True)
    except Exception as e:
        print(f"[boot] 부팅 배선 실패 (무시): {e}")
        boot_status.record("boot", False, e)

    print("🚀 IndieBiz OS 서버 시작")

    # (완료 task 정리는 위 wire_local_subsystems 로 이관 — 몸 독립이라 맥·폰 공유)

    # 다중 노드: 이 기기(맥/허브)를 프레즌스 레지스트리에 자기등록. compute-class·주(主).
    # 폰들이 부팅 시 /nodes/register 로 합류 → "지금 연결된 노드"를 연결로 확인(폰 수 무고정).
    try:
        import device_registry as _dr
        _self = _dr.ensure_self(auth="launcher_session", primary=True)  # eventloop-ok: 부팅 1회, 요청 경로 아님
        print(f"[device_registry] 자기등록: {_self.get('alias')} ({_self.get('device_id')}) "
              f"caps={_self.get('capabilities')}")
        boot_status.record("device_registry", True)
    except Exception as e:
        print(f"[device_registry] 자기등록 실패 (무시): {e}")
        boot_status.record("device_registry", False, e)

    # World Pulse: 펄스 수집 & 자가점검 스케줄 등록 (스케줄러 시작 전에 등록해야 함)
    try:
        from world_pulse import register_pulse_tasks
        register_pulse_tasks()
        print("[WorldPulse] 펄스 수집 & 자가점검 스케줄 등록")
        boot_status.record("WorldPulse", True)
    except Exception as e:
        print(f"[WorldPulse] 등록 실패 (무시): {e}")
        boot_status.record("WorldPulse", False, e)

    # 통합 스케줄러 자동 시작
    from calendar_manager import get_calendar_manager
    calendar_manager = get_calendar_manager()
    calendar_manager.start()

    # 채널 폴러 자동 시작
    from channel_poller import get_channel_poller
    poller = get_channel_poller()
    poller.start()

    # 창고 피드 폴러 자동 시작 — 이웃 공유창고 매니페스트 주기 폴링(AI·토큰 0, 30분 주기)
    try:
        from warehouse_feed import start_poller as _wf_start
        _wf_start()
        print("[창고피드] 이웃 창고 폴러 시작 (30분 주기)")
        boot_status.record("창고피드", True)
    except Exception as e:
        print(f"[창고피드] 폴러 시작 실패 (무시): {e}")
        boot_status.record("창고피드", False, e)

    # 폰 컴패니언 알림 폴러 — 2026-06-06 사용자 요청으로 일단 중단.
    # 알림/걸음/위치 신호를 indiebizOS 에 저장할 필요가 없다고 판단해 비활성화.
    # 재개하려면 아래 3줄의 주석을 해제하면 됨 (NIP-17 DM → SQLite 저장 재개).
    # try:
    #     import phone_notifications
    #     phone_notifications.start_poller(interval=60)
    # except Exception as e:
    #     print(f"[phone_notifications] 폴러 기동 실패: {e}")

    # 시스템 AI Runner 자동 시작 (위임 체인 지원)
    from system_ai_runner import start_system_ai_runner, stop_system_ai_runner
    system_ai_runner = start_system_ai_runner()
    import ibl_continuations
    ibl_continuations.start()
    # 070 발신: 재기동 전에 접수한 통화를 원장에서 이어 간다(관찰 재개·미전달 보고). 실패해도 부팅은 간다.
    try:
        import outbound_call_requests
        import outbound_call_worker
        import asyncio as _asyncio
        _outbound_recovery = _asyncio.get_running_loop().create_task(
            outbound_call_worker.recover(outbound_call_requests.stores()))
        outbound_call_worker.tasks.add(_outbound_recovery)
        _outbound_recovery.add_done_callback(outbound_call_worker.tasks.discard)
        with runtime_work.resident():
            transcript_maintenance = _asyncio.create_task(outbound_call_worker.maintain_transcripts())
    except Exception as e:
        print(f"[전화 발신] 복구 시작 실패 (무시): {e}")

    # Cloudflare 터널 자동 시작 + 공개면 자가검증 — 한 백그라운드 스레드로(순서 보존).
    # ★기동을 lifespan 동기로 두면 내부 sleep(1.5+2)+프로세스 점검이 요청 수신을 막는다
    #   (2026-08-31 윈도우 실측: 6.0초 — 부팅 23.5초의 26%). 터널은 어차피 접속 완료까지
    #   수 초 걸리는 외부 연결이라 부팅이 기다릴 이유가 없고, 자가검증은 원래 8초 유예
    #   후 찌르므로(face_provision.verify_public_face) 순서만 지키면 의미가 같다.
    #   검증 내용: catch-all(빈 404)이면 낡은 ingress — cloudflared 재기동으로 재수렴
    #   (같은 내용 재PUT 은 CF 가 푸시하지 않아 무효 — 실측). 발급된 몸에서만 동작,
    #   맥의 로컬관리 터널은 스킵, 오프라인 부팅 무해.
    try:
        import threading

        def _tunnel_boot():
            try:
                from api_tunnel import auto_start_if_enabled as tunnel_auto_start
                tunnel_auto_start()
            except Exception as e:
                print(f"[Tunnel] 자동 시작 중 오류: {e}")
            try:
                from face_provision import verify_public_face
                verify_public_face()
            except Exception as e:
                print(f"[Tunnel] 공개면 자가검증 실패 (무시): {e}")

        threading.Thread(target=runtime_work.bind_boot(_tunnel_boot, service_children=True), daemon=True, name="tunnel-boot").start()
        boot_status.record("Tunnel", True)
    except Exception as e:
        print(f"[Tunnel] 기동 스레드 시작 실패 (무시): {e}")
        boot_status.record("Tunnel", False, e)

    # 첫 실행 공유창고 — 창고 폴더(공유창고/0~4)를 부팅 시점에 보장한다(멱등).
    # 새 몸(fresh 설치)에서 내 창고 탭을 열기 전에도 폴더가 존재해, 사용자가
    # 파일 탐색기에서 바로 찾고 파일을 넣을 수 있다. (탭·매니페스트가 열릴 때도
    # _ensure_warehouses 가 다시 돌므로 여기 실패는 치명적이지 않다.)
    try:
        from portal_warehouse import _ensure_warehouses
        _ensure_warehouses()
        boot_status.record("공유창고", True)
    except Exception as e:
        print(f"[공유창고] 폴더 보장 실패 (무시): {e}")
        boot_status.record("공유창고", False, e)

    # 첫 실행 임베딩 런타임 공급 — 심층기억·노트북·블로그 검색이 쓰는 런타임(sentence-transformers·sqlite-vec)이
    # 없으면(주로 설치 파일로 깐 윈도우) userData 에 설치한다(백그라운드·멱등, 이미 있으면 즉시 통과).
    # INDIEBIZ_EMBEDDING_RUNTIME_AUTO=0 으로 끌 수 있다. 데스크탑 진입점 전용.
    try:
        from embedding_runtime_provision import provision_async
        provision_async(enabled=os.environ.get("INDIEBIZ_EMBEDDING_RUNTIME_AUTO", "1") != "0")
        boot_status.record("임베딩런타임", True)
    except Exception as e:
        print(f"[임베딩런타임] 시작 실패 (무시): {e}")
        boot_status.record("임베딩런타임", False, e)

    # 첫 실행 ffmpeg 공급 — 라디오(ffplay)·유튜브 재생용 ffmpeg 가 없으면(주로 fresh 윈도우)
    # 정적 빌드를 userData/bin 에 내려받는다(백그라운드·멱등, 시스템 ffmpeg 있으면 즉시 통과).
    # INDIEBIZ_FFMPEG_AUTO=0 으로 끌 수 있다. 재시작 후엔 register_bin_path 만으로 즉시 인식.
    try:
        from ffmpeg_provision import provision_async as _ffmpeg_provision_async
        _ffmpeg_provision_async(enabled=os.environ.get("INDIEBIZ_FFMPEG_AUTO", "1") != "0")
        boot_status.record("ffmpeg공급", True)
    except Exception as e:
        print(f"[ffmpeg공급] 시작 실패 (무시): {e}")
        boot_status.record("ffmpeg공급", False, e)

    # World Pulse: 오늘의 세계 상태 스냅샷 확인 (없으면 백그라운드 수집)
    # 서버 시작을 블로킹하지 않도록 별도 스레드에서 실행
    import threading
    def _deferred_world_pulse():
        try:
            from world_pulse import ensure_today_pulse
            result = ensure_today_pulse()
            status = result.get("status", "unknown")
            if status == "exists":
                print(f"[WorldPulse] 오늘 스냅샷 확인됨 ({result.get('date')})")
            elif status == "collected":
                print(f"[WorldPulse] 오늘 스냅샷 신규 수집 완료 ({result.get('date')})")
            elif status == "error":
                print(f"[WorldPulse] 수집 실패: {result.get('detail')}")
            boot_status.record("WorldPulse:today", True)
        except Exception as e:
            print(f"[WorldPulse] 초기화 실패 (무시): {e}")
            boot_status.record("WorldPulse:today", False, e)
    threading.Thread(target=runtime_work.bind_boot(_deferred_world_pulse), daemon=True).start()
    print("[WorldPulse] 백그라운드 수집 스레드 시작")

    # 파생물 점검은 읽기 전용이다. 생성은 기존 수리/빌드가 소유하며,
    # 부팅이 이미 검사·적용된 변경을 독립적으로 다시 쓰지 않는다.
    def _deferred_derived_freshness():
        try:
            from derived_freshness import enforce_derived_freshness
            ev = enforce_derived_freshness()
            if ev.get("success"):
                print(f"[boot] 파생물 신선도 ✓ ({ev.get('response_ms', 0)}ms)")
            else:
                print(f"[boot] 파생물 신선도 ✗ — {ev.get('error_message')}")
            boot_status.record("파생물신선도", bool(ev.get("success")),
                               detail=ev.get("error_message") or f"{ev.get('response_ms', 0)}ms")
        except Exception as e:
            print(f"[boot] 파생물 신선도 순찰 실패 (무시): {e}")
            boot_status.record("파생물신선도", False, e)
    threading.Thread(target=runtime_work.bind_boot(_deferred_derived_freshness), daemon=True).start()

    # 회상 인코더 예열 — 적재(약 4초)는 배경 스레드가 한다. 재기동 뒤 첫 턴의 일화·기억 회상이 적재를 못 기다려
    # 글자 검색으로만 도는 일을 줄인다(2026-12-16 실측: 재기동 5분 뒤 첫 턴 7628 이 글자 검색만).
    try:
        from tree_recall import warm_encoder
        warm_encoder()  # eventloop-ok: block=False 로 적재 스레드만 띄우고 즉시 돌아온다(sleep 은 block=True 경로뿐)
    except Exception as e:
        print(f"[boot] 회상 인코더 예열 실패 (무시): {e}")

    # 부팅 완료 신고 — 이 줄 이후 uvicorn 이 요청을 받기 시작한다. 느리면 원장을 보라.
    _boot_total = _boot_time.monotonic() - _PROC_T0
    boot_status.record("lifespan", True, detail=f"부팅 총 {_boot_total:.1f}s")
    print(f"[boot] 부팅 완료 — 프로세스 시작 후 {_boot_total:.1f}초 "
          f"(단계별 소요 = /world-pulse/health 의 boot 원장 elapsed)", flush=True)
    # 원장 영속화 — 메모리 전용이면 재시작마다 증발해 추이·몸 간 비교가 불가하다.
    # platform 라벨은 OS 이음매인 여기(api.py)가 공급 — boot_status 는 몸 독립 코어.
    from runtime_utils import get_data_path
    boot_status.persist(get_data_path() / "boot_profile.jsonl",
                        platform_label=sys.platform)

    # IBL MCP HTTP 세션 매니저를 앱 수명 동안 켠다(마운트한 /mcp 가 동작하려면 필수).
    # 실패/미준비면 nullcontext 로 조용히 통과(기존 stdio 경로는 영향 없음).
    _mcp_ctx = _ibl_mcp.session_manager.run() if _ibl_mcp is not None else nullcontext()
    from record_dispatch import start as start_records, stop as stop_records
    start_records()
    try:
        async with _mcp_ctx:
            yield
    finally:
        if "transcript_maintenance" in locals():
            transcript_maintenance.cancel()
            await asyncio.gather(transcript_maintenance, return_exceptions=True)
        from tv_transport import shutdown as stop_tv_transport
        from asyncio import to_thread
        from code_analysis import shutdown as stop_code_analysis
        await to_thread(stop_code_analysis)
        await to_thread(stop_tv_transport)
        stop_records()

    # Cloudflare 터널 종료 — ★own_only: 떠나는 워커는 *자기가 띄운* 터널만 치운다.
    # 마커 전수 소탕을 여기서 하면, 리로드 때 새 워커가 방금 띄운 터널까지 죽여
    # 아무도 다시 안 띄우는 상태로 남는다(api_tunnel.stop_tunnel 주석의 실측 참조).
    try:
        from api_tunnel import stop_tunnel
        result = stop_tunnel(own_only=True)  # eventloop-ok: 종료 1회(서비스 끝난 뒤), 요청 경로 아님
        if result.get("success"):
            print(f"[Tunnel] {result.get('message', '터널 종료됨')}")
    except Exception as e:
        print(f"[Tunnel] 종료 중 오류: {e}")

    # 증류 영속 큐 drain — 유한 대기 뒤 남은 작업은 행으로 남아 다음 부팅이 재개한다.
    try:
        from distill_queue import DistillQueue
        DistillQueue.get().drain()
    except Exception as e:
        print(f"[증류큐] drain 실패 (무시): {e}")

    # 시스템 AI Runner 종료
    ibl_continuations.stop()
    stop_system_ai_runner()

    # 채널 폴러 종료
    poller.stop()

    # 통합 스케줄러 종료
    calendar_manager.stop()

    # ── 유령 워커 봉인 ② 종료 시한 (2026-08-28) ──
    # 07-19 실측: non-daemon 스레드가 graceful shutdown 을 막아 옛 워커가 리로드마다
    # 누적됐다(어느 스레드인지 미규명 — "재발 시 py-spy 로 볼 것"으로 남아 있었다).
    # 종료 절차가 여기(마지막 줄)까지 왔는데도 15초 안에 프로세스가 못 죽으면, 막고
    # 있는 non-daemon 스레드 **이름을 신고하고** 강제 종료한다 — 유령 누적이
    # "15초 지연 + 범인 이름 로그"로 바뀌고, 로그가 미규명 원인을 스스로 지목한다.
    # 정상 종료면 프로세스가 시한 전에 죽으므로 이 데몬 스레드도 함께 사라진다.
    import threading as _th
    import time as _tm

    def _shutdown_deadline(grace: int = 15):
        _tm.sleep(grace)
        blockers = sorted(t.name for t in _th.enumerate()
                          if not t.daemon and t is not _th.main_thread())
        print(f"[shutdown] {grace}초 내 종료 실패 — 막은 non-daemon 스레드: "
              f"{blockers or '(없음 — 메인 스레드 대기)'} — 강제 종료", flush=True)
        os._exit(0)

    _th.Thread(target=_shutdown_deadline, daemon=True,
               name="shutdown-deadline").start()
    print("👋 IndieBiz OS 서버 종료")

app = FastAPI(
    title="IndieBiz OS API",
    description="IndieBiz OS - AI Agent Platform",
    version="0.1.0",
    lifespan=lifespan
)

# IBL MCP over HTTP — warm 엔드포인트 /mcp (additive, stdio 병행). 세션 매니저는 lifespan 에서 켠다.
if _ibl_mcp_app is not None:
    app.mount("/mcp", _ibl_mcp_app)

# CORS 설정 (Electron 및 로컬 개발 환경에서 접근 허용)
# 보안: 허용된 오리진만 명시적으로 지정
ALLOWED_ORIGINS = os.environ.get("CORS_ORIGINS", "").split(",") if os.environ.get("CORS_ORIGINS") else [
    "http://localhost:5173",      # Vite 개발 서버
    "http://localhost:3000",      # React 개발 서버
    "http://127.0.0.1:5173",
    "http://127.0.0.1:3000",
    "app://.",                    # Electron 앱
    "file://",                    # Electron 로컬 파일
]

# 외부 노출 호스트 자동 추가 (원격 접속용) — tunnel_config.json + public_face.json 양쪽.
# ★api_launcher_web 에 리스트를 맡긴다: (1) 외부 판별(_load_external_hostnames)과 CORS 가
# 같은 호스트 집합을 읽어 비대칭이 생기지 않고, (2) 얼굴을 새로 발급하면
# reload_external_hostnames() 가 이 리스트를 제자리 수정해 재시작 없이 반영된다.
# 옛 구현은 tunnel_config 만 임포트 시점 1회 읽어서, tailscale funnel 로 켠 ts.net 주소가
# '외부'로는 잡히는데 CORS 에선 끝까지 막혔다.
try:
    from api_launcher_web import register_cors_origins as _register_cors_origins
    _register_cors_origins(ALLOWED_ORIGINS)
except Exception:
    pass

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
)


# === 원격 접근 인증 게이트 ===
# 데이터 엔드포인트(/projects, /switches, /system-ai/chat 등)는 데스크탑과 공유되어
# 로컬에선 무인증으로 열려 있다. 터널을 통해 들어온 외부 요청에 대해서만 런처 세션을
# 강제해, 비밀번호 없이 데이터·API 키가 새는 것을 막는다. (localhost 데스크탑은 통과)
# ★fail-closed (2026-07-25) — 옛 구현은 이 블록 전체를 `except Exception: pass` 로
# 감싸고 그 통과를 "보수적"이라 불렀지만, 실제로는 fail-open 이었다: import 나
# verify_session 이 어떤 이유로든 던지면 인증 없이 전부 통과했다. 판정자
# (is_external_request)는 "로컬임이 증명될 때만 로컬"로 공들여 fail-closed 인데,
# 래퍼 한 줄이 그 규율을 통째로 무효화하는 구조였다.
#
# 실패를 두 종류로 나눠 각각 정직한 코드로 답한다:
#   ① 판정 불능(게이트 고장·import 실패) → 503. 이 요청이 로컬인지 외부인지 *모르는*
#      것이므로 통과시킬 수 없다. 게이트가 완전히 깨지면 앱 전체가 조용히 열리는 대신
#      시끄럽게 멈춘다 — 침묵 노출보다 시끄러운 고장이 낫다.
#   ② 외부로 판정됨 + 세션 검증 불능/실패 → 401. 세션을 확인하지 못했으면
#      세션은 확인되지 않은 것이다.
@app.middleware("http")
async def remote_access_guard(request: Request, call_next):
    if request.method != "OPTIONS":
        # ① 외부/로컬 판정 — 실패 시 통과 불가
        try:
            from api_launcher_web import (
                is_external_request,
                is_public_remote_path,
                verify_session,
            )
            external = is_external_request(request)
        except Exception as e:
            print(f"[AuthGate] 판정 불능 → 거절 ({request.method} {request.url.path}): {e}")
            return JSONResponse(
                {"detail": "인증 게이트 오류로 요청을 거절했습니다."},
                status_code=503,
            )

        session_ok = False
        if external:
            path = request.url.path
            # ② 세션 검증 — 예외는 '미인증'으로 친다(fail-closed)
            try:
                from asyncio import to_thread
                session_ok = bool(await to_thread(verify_session, request))
                allowed = session_ok or is_public_remote_path(request.method, path)
            except Exception as e:
                print(f"[AuthGate] 세션 검증 실패 → 미인증 처리 ({request.method} {path}): {e}")
                allowed = False
            if not allowed:
                return JSONResponse(
                    {"detail": "인증이 필요합니다. 원격 런처에 로그인하세요."},
                    status_code=401,
                )
        # ③ 요청 주체(principal) — 전송 관문이 한 번 세운다. 이후 경로는 좁힐 수만 있다
        #    (docs/EXTERNAL_SERVICE_APP_HANDOFF.md §3-3). 외부 공개 경로(세션 없음)=anonymous,
        #    로컬·세션 검증=owner. 자체 인증 경로(limb/포털/nas)는 자기 관문에서 더 좁힌다.
        try:
            import principal as _principal
            _principal.set_transport(_principal.transport_principal(external, session_ok))
        except Exception as e:
            print(f"[AuthGate] 주체 설정 실패 → 거절 ({request.method} {request.url.path}): {e}")
            return JSONResponse({"detail": "인증 게이트 오류로 요청을 거절했습니다."}, status_code=503)
    return await call_next(request)


# === 공개 얼굴 직접 서빙 게이트웨이 (public_face) ===
# Host 가 data/public_face.json 의 direct_hosts 에 있을 때만(예: tailscale funnel 의
# *.ts.net) Worker 의 공개 경로 지도를 백엔드 안에서 적용한다. 나중에 정의된 미들웨어가
# 바깥(먼저 실행) — 매핑된 공개 경로는 인증 게이트 전에 처리, 매핑 밖 경로는 그대로
# 통과해 위의 remote_access_guard 가 받는다(직접 서빙 호스트도 '외부'로 판별되도록
# _load_external_hostnames 가 public_face.json 을 합류해 읽는다).
@app.middleware("http")
async def public_face_gateway(request: Request, call_next):
    try:
        import face_config
        import public_face
        host = request.headers.get("host") or ""
        if face_config.is_direct_host(host):
            resp = await public_face.handle(request)
            if resp is not None:
                return resp
    except Exception as e:
        # 게이트웨이 오류가 전체 서비스를 막지 않게 — 통과 시 인증 게이트가 받는다
        print(f"[PublicFace] 게이트웨이 오류 (통과): {e}")
    return await call_next(request)

# 매니저 인스턴스
project_manager = ProjectManager(BASE_PATH)
switch_manager = SwitchManager()


# ============ 라우터 임포트 및 매니저 주입 ============

from api_projects import router as projects_router, init_managers as init_projects_managers, init_multi_chat_manager as init_projects_multi_chat
from api_switches import router as switches_router, init_manager as init_switches_manager
from api_config import router as config_router, init_manager as init_config_manager
from api_config_tiers import router as config_tiers_router
from api_env import router as env_router
from api_system_ai import router as system_ai_router
from api_onboarding import router as onboarding_router  # 첫 성공 온보딩(후보 탐지·실응답 검증)
from api_agents import router as agents_router, init_manager as init_agents_manager
from api_conversations import router as conversations_router, init_manager as init_conversations_manager
from api_websocket import router as websocket_router, init_manager as init_websocket_manager
from api_packages import router as packages_router
from api_scheduler import router as scheduler_router
from api_notifications import router as notifications_router
from api_gmail import router as gmail_router
from api_business import router as business_router, init_manager as init_business_manager
from api_health import router as health_router
from api_finance import router as finance_router
from api_multi_chat import router as multi_chat_router, init_manager as init_multi_chat_manager
from api_pcmanager import router as pcmanager_router
from api_photo import router as photo_router
from api_music import router as music_router
from api_ytrelay import router as ytrelay_router
from api_nas import router as nas_router
from api_nas_hls import router as nas_hls_router
from api_showcase import router as showcase_router
from api_family_news import router as family_news_router
from api_portal import router as portal_router
from api_warehouse_feed import router as warehouse_feed_router
from api_bulletin import router as bulletin_router
from api_report import router as report_router
from api_public_page import router as public_page_router
from api_launcher_web import router as launcher_web_router
from api_tunnel import router as tunnel_router, auto_start_if_enabled as tunnel_auto_start
from face_provision import router as face_provision_router
from api_ibl import router as ibl_router
from api_nodes import router as nodes_router
from api_limb import router as limb_router
from api_media import router as media_router
from api_xray import router as xray_router
from api_prompt_composition import router as prompt_composition_router
from api_guides import router as guides_router
from api_coding import router as coding_router
from api_documents import router as documents_router
from api_spreadsheets import router as spreadsheets_router
from api_lecture_workspace import router as lecture_workspace_router

# 매니저 주입
init_projects_managers(project_manager, switch_manager)
init_switches_manager(switch_manager)
init_config_manager(project_manager)
init_agents_manager(project_manager)
init_conversations_manager(project_manager)
init_websocket_manager(project_manager)
init_business_manager()
init_multi_chat_manager()  # AI 설정은 필요시 전달

# 다중채팅 매니저를 api_projects에도 주입 (휴지통 통합용)
from api_multi_chat import get_manager as get_multi_chat_manager
init_projects_multi_chat(get_multi_chat_manager())


# ============ 라우터 등록 ============

app.include_router(projects_router, tags=["projects"])
app.include_router(switches_router, tags=["switches"])
app.include_router(config_router, tags=["config"])
app.include_router(config_tiers_router, tags=["config"])
app.include_router(env_router, tags=["env"])  # 로컬 전용 — is_public_remote_path 등록 금지
import public_face as _public_face
_public_face.attach_app(app)  # 직접 서빙 인프로세스 프록시 연결
app.include_router(_public_face.router, tags=["public-face"])  # 로컬 전용 — is_public_remote_path 등록 금지
app.include_router(system_ai_router, tags=["system-ai"])
app.include_router(onboarding_router, tags=["system-ai"])  # 로컬 전용 — 키를 받는다, is_public_remote_path 등록 금지
app.include_router(agents_router, tags=["agents"])
app.include_router(conversations_router, tags=["conversations"])
app.include_router(websocket_router, tags=["websocket"])
app.include_router(packages_router, tags=["packages"])
app.include_router(scheduler_router, tags=["scheduler"])
app.include_router(notifications_router, tags=["notifications"])
app.include_router(gmail_router, tags=["gmail"])
app.include_router(business_router, tags=["business"])
app.include_router(health_router, tags=["health-sync"])
from api_runtime import router as runtime_router, RuntimeAdmission
app.include_router(runtime_router)
app.add_middleware(RuntimeAdmission)
app.include_router(finance_router, tags=["finance-sync"])
app.include_router(multi_chat_router, tags=["multi-chat"])
app.include_router(pcmanager_router, tags=["pcmanager"])
app.include_router(photo_router, tags=["photo"])
app.include_router(music_router, tags=["music"])  # 로컬 전용 — is_public_remote_path 등록 금지 (외부=런처 세션)
app.include_router(ytrelay_router, tags=["yt-relay"])  # 로컬 전용 — is_public_remote_path 등록 금지 (외부=런처 세션)
app.include_router(nas_router, tags=["nas"])
app.include_router(nas_hls_router, tags=["nas-hls"])   # /nas/* 는 이미 자체 세션 인증 공개 경로
app.include_router(showcase_router, tags=["showcase"])
app.include_router(family_news_router, tags=["family-news"])
app.include_router(portal_router, tags=["portal"])
app.include_router(warehouse_feed_router, tags=["warehouse-feed"])
from warehouse_likes import router as warehouse_likes_router
app.include_router(warehouse_likes_router, tags=["portal"])  # 창고 파일 좋아요 (/portal/like)
app.include_router(bulletin_router, tags=["bulletin"])
app.include_router(report_router, tags=["report"])
app.include_router(public_page_router)
app.include_router(launcher_web_router, tags=["launcher-web"])
app.include_router(tunnel_router, tags=["tunnel"])
app.include_router(face_provision_router, tags=["tunnel-provision"])  # 로컬 전용 — is_public_remote_path 등록 금지
app.include_router(ibl_router, tags=["ibl"])
from api_records import router as records_router
app.include_router(records_router, tags=["records"])
app.include_router(nodes_router, tags=["nodes"])
app.include_router(limb_router, tags=["limb"])  # /limb/* 는 자체 limb key 인증 (is_public_remote_path 등록)
app.include_router(media_router, tags=["media"])  # /media/* 세션 게이트, /limb/resident/media/* 등록 자격+grant, /media/content/* grant 토큰
from api_member_pcs import router as member_pcs_router
app.include_router(member_pcs_router)
from api_external_users import router as external_users_router
app.include_router(external_users_router)  # 주인 전용 관리창 — 공개 경로 등록 금지
from api_member_talk import router as member_talk_router
app.include_router(member_talk_router, tags=["member"])  # /m/talk 회원 대화창 — 기기 서명 등록 + 회원 열쇠
app.include_router(xray_router, tags=["xray"])
app.include_router(prompt_composition_router)  # 로컬 전용 — is_public_remote_path 등록 금지 (프롬프트·기억 본문)
app.include_router(coding_router)
from api_process_sessions import router as process_sessions_router
app.include_router(process_sessions_router)
from api_remote_process import router as remote_process_router
app.include_router(remote_process_router)
from api_conversation_rewind import router as conversation_rewind_router
app.include_router(conversation_rewind_router)
from api_code_analysis import router as code_analysis_router
app.include_router(code_analysis_router)
app.include_router(documents_router)
app.include_router(spreadsheets_router)
app.include_router(guides_router)  # 로컬 전용 — is_public_remote_path 등록 금지 (가이드 본문·편집)
app.include_router(lecture_workspace_router, tags=["lecture-workspace"])

from api_phone import router as phone_router
app.include_router(phone_router, tags=["phone"])

# ============ NAS Finder 정적 파일 마운트 ============
# 주의: 마운트는 반드시 라우터 등록 **후**에 해야 함
static_path = BACKEND_PATH / "static" / "nas"
if static_path.exists():
    app.mount("/nas/app", StaticFiles(directory=str(static_path), html=True), name="nas_app")


# ============ 헬스 체크 ============

@app.get("/")
async def root():
    return {"status": "ok", "message": "IndieBiz OS Server", "version": "0.1.0"}

@app.get("/health")
async def health_check():
    # live_turns — 이 워커가 **지금** 열어 두고 있는 에피소드 id (2026-08-23, ep1689).
    # ★왜 여기에: 옛 적용 수행자(다른 프로세스)는 라이브에 쓰기 전 "도는 턴이 있나"를 원장
    #   (episode_log.ended_at) 한 벌로만 물었다. 그 한 벌이 틀리자(살아 있는 행이 고아로
    #   잘못 닫힘) 물어볼 곳이 없어 10초 뒤 써버렸고 리로드가 그 턴을 끊었다.
    #   기록이 아니라 **프로세스 자신**에게 묻는 두 번째 출처다. id 만 싣는다(내용 없음).
    live_turns = []
    live_turns_observation = "known"
    try:
        from episode_logger import live_episode_ids
        live_turns = live_episode_ids()
    except Exception:
        live_turns_observation = "unknown"
    # restart_controller — "워커(나)는 살아 있으나 제어자가 없다"를 여기서 드러낸다(2026-10-26 pid 39960 무음
    # 사망: 11:38 편집이 재기동으로 안 올라오고 restart --wait 가 접수함에 머물렀다). 판정은 pid+출생시각.
    try:
        from restart_process import controller_presence
        presence = controller_presence(BASE_PATH)
        controller = {k: presence.get(k) for k in ("verdict", "controller", "controller_alive", "state_age_s", "phase")}
    except Exception as exc:
        controller = {"verdict": "unknown", "error": f"{type(exc).__name__}: {exc}"}
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "base_path": str(BASE_PATH),
        "live_turns": live_turns,
        "live_turns_observation": live_turns_observation,
        "restart_controller": controller,
    }


@app.get("/ping")
async def ping():
    """경량 생존 신호 — 피어(다른 몸)가 인증 없이 '연결됐나'만 확인. 민감정보 없음.
    폰 계기판이 맥(집 PC)의 연결상태를 표시할 때 이 엔드포인트를 핑한다(공개 경로)."""
    try:
        from runtime_utils import detect_body
        kind = detect_body().get("kind", "")
    except Exception:
        kind = ""
    return {"ok": True, "kind": kind}


# ============ 이미지 서빙 ============

@app.get("/image")
async def serve_image(path: str):
    """
    로컬 이미지 파일 서빙

    보안 강화:
    - realpath로 심볼릭 링크 우회 방지
    - 허용된 디렉토리 목록으로 접근 제한
    - 파일 확장자 검증
    """
    import os.path

    # /outputs/ 또는 /captures/로 시작하는 상대 경로를 절대 경로로 변환
    if path.startswith('/outputs/') or path.startswith('/captures/'):
        path = str(BASE_PATH / 'data' / path.lstrip('/'))

    # realpath: 심볼릭 링크를 모두 해석한 실제 경로 반환
    # (abspath만 사용하면 심볼릭 링크 우회 공격에 취약)
    real_path = os.path.realpath(path)

    # 허용된 기본 디렉토리 목록
    allowed_bases = [
        str(BASE_PATH),
        os.path.expanduser("~"),  # 사용자 홈 디렉토리 (사진 등)
    ]

    # 환경변수로 추가 허용 경로 설정 가능
    extra_paths = os.environ.get("ALLOWED_IMAGE_PATHS", "")
    if extra_paths:
        allowed_bases.extend(extra_paths.split(os.pathsep))

    # 허용된 경로인지 확인
    is_allowed = any(
        real_path.startswith(os.path.realpath(base))
        for base in allowed_bases
    )

    if not is_allowed:
        return {"error": "접근 권한 없음"}

    if not os.path.exists(real_path):
        return {"error": "파일을 찾을 수 없음"}

    # 파일인지 확인 (디렉토리 접근 방지)
    if not os.path.isfile(real_path):
        return {"error": "파일만 접근 가능"}

    ext = os.path.splitext(real_path)[1].lower()
    if ext not in ['.jpg', '.jpeg', '.png', '.gif', '.webp']:
        return {"error": "이미지 파일만 허용"}

    mime_types = {
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.png': 'image/png',
        '.gif': 'image/gif',
        '.webp': 'image/webp'
    }

    return FileResponse(real_path, media_type=mime_types.get(ext, 'image/jpeg'))


# ============ 메인 ============

# 리로드 감시에서 빼는 것 — 서버가 import 하지 않는 파일들(가드가 이 이름을 읽는다).
# ★`_[!_]*.py` = 밑줄 하나로 시작하는 스크래치(2026-08-27 실측 사고: 수리 턴이 이빨
#   실측 사본을 `backend/_it51_teeth.py` 로 만들자 리로드가 그 턴 자신을 끊어 격리
#   스테이징이 apply 전에 좌초했다 — 08-23 `test_*.py` 사건과 같은 부류, 다른 이름).
#   `[!_]` 가 `__init__.py`(산 배관)를 지킨다 — 가드 L5·L6 이 양쪽을 실측한다.
RELOAD_EXCLUDES = ["test_*.py", "*_test.py", "conftest.py", "_[!_]*.py"]


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("INDIEBIZ_API_PORT", 8765))

    print(f"🚀 IndieBiz OS 서버 시작: http://localhost:{port}")

    # 프로덕션(패키징)에서는 reload 비활성화 (파일 감시자 오류 방지)
    is_production = os.environ.get("INDIEBIZ_PRODUCTION", "").lower() in ("1", "true")

    # 파일 감시·검사·drain은 외부 제어자가 소유한다. 실행 워커는 항상 1개.
    uvicorn.run(
        app,
        # 기본 localhost 전용. 분산 IBL LAN 테스트 등 LAN 도달이 필요하면 .env 에
        # INDIEBIZ_BIND_HOST=0.0.0.0 으로 opt-in(=LAN 노출, 외부요청 인증 게이트는
        # 터널 호스트네임 기준이라 LAN 직결은 우회됨 — 신뢰 LAN에서만).
        host=os.environ.get("INDIEBIZ_BIND_HOST", "127.0.0.1"),
        port=port,
        reload=False,
        # ★서버가 **한 번도 import 하지 않는 파일**로는 재기동하지 않는다 (2026-08-23).
        #   실측 사고: 다른 세션이 `backend/test_each_envelope_remedy.py` 를 새로 쓰자
        #   WatchFiles 가 이를 감지해 08:12:38 에 리로드 → [SystemAIRunner] 시스템 AI 중지 →
        #   그 순간 20분째 돌던 30회차 상상훈련 턴이 **종료 기록도 못 남기고 끊겼다**
        #   (episode 1627 = ORPHAN). 위 reload_delay 주석이 말하는 "자기 컨텍스트를 잃는
        #   자해 패턴"과 같은 부류인데, 디바운스로는 못 막는다 — 편집이 한 번뿐이었다.
        #   시험 파일·conftest 는 app 의 import 그래프에 없다. 감시할 이유가 애초에 없다.
        reload_excludes=RELOAD_EXCLUDES,
        reload_delay=2.0,
        log_level="warning"
    )
