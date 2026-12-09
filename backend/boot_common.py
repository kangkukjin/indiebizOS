"""boot_common.py — 몸 독립 부팅 배선 (shared boot wiring)

모든 indiebizOS 인스턴스가 *하드웨어와 무관하게* 켜야 하는 서브시스템을 한 곳에서
배선한다. 맥(`api.py`)·폰(`phone_api.py`)·미래 플랫폼(윈도우 등)이 부팅 시 모두
`wire_local_subsystems()` 를 호출한다.

설계 원칙 (헌법1조 — substrate/superstructure 이음매):
  - **몸 독립(superstructure)** 부팅은 여기 한 곳. 순수 로컬·하드웨어 무관한 서브시스템
    (에피소드 기록, 로컬 메모리 DB 보장 등)은 반드시 여기 추가한다 → 새 몸의 진입점을
    손으로 만들 때 *빠뜨릴 수 없게*.
  - **몸 종속** 부팅(터널·임베딩 모델 로딩·world_pulse 수집기·채널 폴러 등)은 각 진입점이
    `profile` 게이트로 *명시적으로* 분기한다 — 여기 넣지 않는다.

배경: 에피소드 로거가 맥 진입점(api.py)에만 배선돼 있어, 폰 진입점(phone_api.py)을 별도로
만들 때 침묵으로 누락됐다(폰에 world_pulse.db 미생성 → 실행 회고 불가). 몸 독립 서브시스템이
몸 종속 진입점에 갇혀 있던 것이 원인. 이 모듈이 그 이음매를 바로잡는다.
"""


def _start_function_install(tag, *, defer_updates):
    """First boot needs the catalog. During updates readers can use its last published revision."""
    import threading
    import time
    from function_install import install
    from function_store import catalog
    from runtime_utils import get_base_path

    base = get_base_path()

    def apply():
        started = time.monotonic()
        try:
            result = install(base)
            print(f"{tag} 관용구 원장 설치: 갱신 {len(result['updated'])}건 · "
                  f"충돌 {len(result['conflicts'])}건 ({time.monotonic() - started:.1f}s)", flush=True)
            return result
        except Exception as exc:
            print(f"{tag} 관용구 원장 설치 실패: {exc}", flush=True)
            return False

    if not defer_updates or not catalog(base / 'data/workflows')['functions']:
        return apply()
    from runtime_work import bind_boot
    threading.Thread(target=bind_boot(apply, label="function-catalog-install"),
                     name="function-catalog-install", daemon=True).start()
    return "background"


def wire_local_subsystems(profile: str = None, *, defer_catalog_updates=False) -> dict:
    """몸 독립 부팅 서브시스템을 켠다.

    각 단계는 독립 try 로 감싼다 — 하나가 실패해도 나머지와 부팅은 계속된다
    (에피소드 기록 실패가 시스템 본체에 영향을 주면 안 된다).

    Args:
        profile: 호출 몸 식별용(로그 가독성). "mac" | "phone" | ... — 동작 분기엔
                 쓰지 않는다(몸 독립이므로). 몸별 차이는 각 진입점의 게이트가 책임진다.

    Returns:
        {서브시스템명: 성공여부} dict.
    """
    from ibl_engine import register_compress_caller
    from consciousness_agent import oneshot_ai_call
    register_compress_caller(oneshot_ai_call)
    results = {}
    tag = f"[boot:{profile}]" if profile else "[boot]"

    # ★이 배선은 **부팅 주체가 아닌 프로세스**도 부를 수 있다 (2026-08-23, ep1689):
    #   격리 사본에서 띄운 프로브가 INDIEBIZ_BASE_PATH 를 라이브로 겨눈 채 이 함수를
    #   불렀고, 라이브 데이터에 부팅용 부작용(고아 회수·완료 task 정리)을 냈다.
    #   고아 회수는 이제 스스로 주인을 확인하지만(episode_logger._owner_is_alive),
    #   **되돌릴 수 없는 부작용(삭제)** 은 여기서 게이트가 막는다.
    other_body = _another_body_is_live()

    if other_body:
        results["function_catalog"] = "skipped"
    else:
        try:
            results["function_catalog"] = _start_function_install(tag, defer_updates=defer_catalog_updates)
        except Exception as exc:
            results["function_catalog"] = False
            print(f"{tag} 관용구 원장 설치 실패: {exc}")

    # 에피소드 로거: 사용자 명령 → 최종 응답까지 1턴을 로컬 SQLite(world_pulse.db)에 기록한다.
    # 순수 로컬, 하드웨어 무관 — 모든 몸이 자기 실행을 (성공·실패 모두) 회고할 수 있어야 한다.
    # install() 이 자기 스키마(episode_log/episode_summary)도 보장하므로 추가 DB 초기화 불필요.
    try:
        from episode_logger import EpisodeLogger
        EpisodeLogger.install()
        results["episode_logger"] = True
        print(f"{tag} 에피소드 로거 설치")
    except Exception as e:
        print(f"{tag} 에피소드 로거 설치 실패 (무시): {e}")
        results["episode_logger"] = False

    # 증류 영속 큐 재개 **무장**: 이전 프로세스가 못 끝낸 기억 쓰기(pending/running 행)는
    # 부팅 주체만 이어 돈다 — 프로브가 라이브 큐를 집어 가면 두 몸이 같은 턴을 두 번 증류한다.
    # 실제 재개는 system AI 러너가 선 뒤(start_system_ai_runner)가 한다 — 여기서 러너를
    # 만들면 패키지·프롬프트가 서기 전의 러너가 싱글턴으로 굳는다.
    if other_body:
        results["distill_resume"] = "skipped"
    else:
        try:
            from distill_queue import DistillQueue
            DistillQueue.get().arm_resume()
            results["distill_resume"] = "armed"
        except Exception as e:
            print(f"{tag} 증류 큐 무장 실패 (무시): {e}")
            results["distill_resume"] = False

    # 보존 기간이 지난 종료 task 정리(L84-2 수리 2026-10-20 — 옛 동작은 status='completed' 행을 부팅마다
    # 전부 지워 접수증 status_url 이 재기동을 넘기지 못했다): 프로젝트별 conversations.db +
    # system_ai_memory.db 에서 TASK_RETENTION_DAYS 가 지난 종료 행만 묘비로 바꾼다. 순수 로컬 SQLite, 하드웨어 무관 —
    # 폰-자아도 로컬에서 에이전트를 돌려 task 를 쌓으므로 같이 정리받아야 한다(맥 진입점에만
    # 있던 것이 폰서 침묵 누락이었다). 경로는 runtime_utils 가 INDIEBIZ_BASE_PATH 로 몸별 해소.
    if other_body:
        # 이미 이 몸의 백엔드가 떠 있다 = 나는 부팅 주체가 아니다(프로브·스크립트 등).
        # 남의 삶을 정리하지 않는다 — 건너뛴 사실은 말한다(침묵 생략 금지).
        print(f"{tag} 완료 task 정리 건너뜀 — 이미 도는 백엔드가 있다(부팅 주체 아님)")
        results["task_cleanup"] = "skipped"
    else:
        try:
            from runtime_utils import get_base_path, get_data_path
            results["task_cleanup"] = _cleanup_completed_tasks(get_base_path(), get_data_path(), tag)
        except Exception as e:
            print(f"{tag} task 정리 실패 (무시): {e}")
            results["task_cleanup"] = False

    # 시스템 프로젝트(앱모드/수동모드) 폴더 보장: 런처의 앱/수동 모드가 IBL 실행 시
    # project_path 컨텍스트로 쓰는 홀더 폴더다. projects/ 는 런타임 상태(gitignore·미번들)라
    # fresh 설치(특히 윈도우 패키지)엔 없어, api_ibl 의 p.exists() 게이트가 실패 → 앱/수동
    # 모드 도구가 "활성 프로젝트 경로 없음"으로 전멸했다. 없으면 만들어 자가 치유(멱등).
    # 몸 독립 — 폰-자아도 앱/수동 표면을 쓰므로 같이 보장받아야 한다.
    try:
        from project_manager import ProjectManager
        made = ProjectManager().ensure_system_projects()
        results["system_projects"] = True
        if made:
            print(f"{tag} 시스템 프로젝트 폴더 생성: {', '.join(made)}")
    except Exception as e:
        print(f"{tag} 시스템 프로젝트 보장 실패 (무시): {e}")
        results["system_projects"] = False

    # 캘린더 매니저 합성: 저장 골격(calendar_manager, 데이터층)에 실행·렌더 믹스인
    # (calendar_actions/html, 서비스층)을 조립해 등록 — import 자체가 등록이다.
    try:
        import calendar_actions  # noqa: F401 — 로드 말미의 register_manager_class 가 등록
        results["calendar_assembly"] = True
    except Exception as e:
        print(f"{tag} 캘린더 합성 실패: {e}")
        results["calendar_assembly"] = False

    # 시스템 라우터 인지 능력 등록: ibl_routing(언어층)은 delegate/agents/world 같은
    # 시스템 기능의 이름만 알고, 구현(인지층 routing_system)은 여기서 주입한다(의존 역전 —
    # 2026-08-05 감사 ⑦ 후반부). 몸 독립 — 어느 몸이든 IBL 시스템 라우터를 쓰려면 필요.
    # 실패 시 부팅은 계속되지만 위임·자가점검 계열이 "능력 미등록" 에러를 낸다(침묵 아님).
    try:
        from routing_system import register_all
        register_all()
        if not other_body:
            from task_workers import arm_resume
            arm_resume()
        results["system_capabilities"] = True
        print(f"{tag} 시스템 라우터 능력 등록")
    except Exception as e:
        print(f"{tag} 시스템 라우터 능력 등록 실패: {e}")
        results["system_capabilities"] = False
    if not other_body:
        try:
            from part_lifecycle import recover_previous_parts, yield_to_base
            recover_previous_parts()
            yielded = yield_to_base()
            if yielded:
                print(f"{tag} 기본으로 올라온 부품 정리: {', '.join(yielded)}")
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            # ImportError 도 이 단계에서 멈춘다 — 놓치면 아래 명사 능력 등록까지 통째로 건너뛴다
            # (2026-12-09 폰: packaging 부재로 프로젝트·폴더·창고·채널 낱말이 미등록).
            print(f"{tag} 이전 부품 복구 확인 필요: {exc}")
            results["previous_parts"] = False
    # ⑩ 몸의 명사 생애주기(2026-10-05) — 서비스층 명사(채팅방·창고·채널 설정·미디어)는 인지층이 import 할 수 없어
    # 조립 루트가 직접 주입한다(라우터는 이름만 안다 — 위와 같은 의존 역전).
    try:
        from ibl_routing import register_system_capabilities
        from coding_collaboration import resolve_workspace
        from coding_worker_tools import configure_worker
        from execution_situation import set_feedback
        from code_diagnostics import observe as code_feedback
        set_feedback(code_feedback)
        register_system_capabilities({'collaboration_workspace': resolve_workspace,
                                      'collaboration_executor': configure_worker})
        from launcher_ops import project_op, folder_op, trash_op, switch_manage_op
        from chat_room_ops import chat_room_op
        from warehouse_ops import warehouse_op
        from warehouse_admin import my_warehouse_op
        from channel_settings_ops import channel_op
        import media_ops
        import task_receipts
        register_system_capabilities({"project_op": project_op, "folder_op": folder_op, "trash_op": trash_op,
                                      "switch_manage_op": switch_manage_op,
                                      "chat_room_op": chat_room_op, "warehouse_op": warehouse_op,
                                      "my_warehouse_op": my_warehouse_op, "channel_op": channel_op,
                                      "media_op": media_ops.media_op})
        task_receipts.register(media_ops.TRANSCODE_KIND, media_ops.task_status)
        task_receipts.register(media_ops.HLS_KIND, media_ops.task_status)
        import outbound_call_requests as calls
        task_receipts.register('outbound_call', calls.task_status, calls.task_cancel)
        from research_threads import install as install_research
        from research_runner import stream, summarize, install_search
        from research_library import ResearchLibrary
        install_search(lambda store, query: ResearchLibrary(store).search(query))
        install_research(stream, summarize)
        results["noun_capabilities"] = True
    except Exception as e:
        print(f"{tag} 명사 생애주기 능력 등록 실패: {e}")
        results["noun_capabilities"] = False

    return results


def _another_body_is_live() -> bool:
    """이 몸의 백엔드가 **이미** 응답하고 있는가 = 이 프로세스는 부팅 주체가 아니다.

    부팅 중인 진입점 자신은 아직 포트를 서비스하지 않으므로 False 를 받는다(리로드도
    옛 워커 종료 → 새 워커 기동 순서라 겹치지 않는다). 살아 있는 서버 곁에서 뜬 임시
    프로세스만 True 를 받는다.

    stdlib(urllib)만 쓴다 — 폰 번들 안전(이 모듈의 규약). 못 물으면 False(=부팅 주체로
    보고 종전 동작 유지) — 게이트가 부팅을 볼모로 잡지 않는다.
    """
    import os
    import urllib.request
    url = f"http://127.0.0.1:{os.environ.get('INDIEBIZ_API_PORT', '8765')}/health"
    try:
        with urllib.request.urlopen(url, timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


# 종료(completed/failed/cancelled) 작업 행의 보존 기간(일). 접수증(status_url)은 재기동을 넘겨 살아야 하므로
# 부팅은 이 기간이 지난 종료 행만 지우고, 지울 때 묘비(task_tombstones)를 남긴다 — 조회가 '접수 기록 없음'과
# '종료 후 소실'을 가를 수 있게(delegation_tasks.missing_explanation). 진행 중(pending 등) 행은 건드리지 않는다.
TASK_RETENTION_DAYS = 30
TERMINAL_TASK_STATUSES = ("completed", "failed", "cancelled")


def _prune_terminal_tasks_in(db_path, retention_days=TASK_RETENTION_DAYS) -> int:
    """한 SQLite 파일의 tasks 에서 보존 기간이 지난 종료 행을 묘비(task_tombstones)로 바꾼다. 지운 행 수.

    stdlib 만 사용(폰 번들 안전). tasks 표가 없으면 0. 묘비는 task_id·status·delegated_to·created_at·
    completed_at·pruned_at 만 — 결과 전문은 보존하지 않는다(소실 사실 자체를 알리는 것이 목적)."""
    import sqlite3
    conn = sqlite3.connect(str(db_path), timeout=3)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
            return 0
        conn.execute("""
            CREATE TABLE IF NOT EXISTS task_tombstones (
                task_id TEXT PRIMARY KEY, status TEXT, delegated_to TEXT,
                created_at TEXT, completed_at TEXT,
                pruned_at TEXT DEFAULT CURRENT_TIMESTAMP
            )""")
        marks = ",".join("?" * len(TERMINAL_TASK_STATUSES))
        rows = conn.execute(
            f"SELECT task_id, status, delegated_to, created_at, completed_at FROM tasks "
            f"WHERE status IN ({marks}) AND COALESCE(completed_at, created_at) < datetime('now', ?)",
            (*TERMINAL_TASK_STATUSES, f"-{int(retention_days)} days")).fetchall()
        if not rows:
            return 0
        conn.executemany(
            "INSERT OR REPLACE INTO task_tombstones (task_id, status, delegated_to, created_at, completed_at) "
            "VALUES (?, ?, ?, ?, ?)", rows)
        conn.executemany("DELETE FROM tasks WHERE task_id = ?", [(r[0],) for r in rows])
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def _cleanup_completed_tasks(base_path, data_path, tag: str) -> bool:
    """projects.json 의 각 프로젝트 conversations.db + system_ai_memory.db 에서 보존 기간이 지난 종료 task 를 묘비로.

    stdlib(json/sqlite3/pathlib)만 사용 — 새 backend 모듈 의존 없음(폰 번들 안전).
    옛 동작(완료 행 전부 삭제)은 백그라운드 접수증이 재기동 뒤 404 가 되는 원인이었다(긴문장 84회차 L84-2).
    """
    import json
    from pathlib import Path

    cleaned = 0
    projects_file = base_path / "projects" / "projects.json"
    if projects_file.exists():
        with open(projects_file, "r", encoding="utf-8") as f:
            projects = json.load(f)
        for proj in projects:
            if proj.get("type") != "project":
                continue
            db = Path(proj.get("path", "")) / "conversations.db"
            if db.exists():
                try:
                    cleaned += _prune_terminal_tasks_in(db)
                except Exception:
                    pass

    # 시스템 AI 메모리 DB 도 정리
    sys_db = data_path / "system_ai_memory.db"
    if sys_db.exists():
        try:
            cleaned += _prune_terminal_tasks_in(sys_db)
        except Exception:
            pass

    if cleaned > 0:
        print(f"{tag} 보존 기간({TASK_RETENTION_DAYS}일) 지난 종료 task {cleaned}건 묘비로 정리")
    return True
