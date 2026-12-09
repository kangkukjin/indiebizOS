"""health_probes.py — IBL 건강 점검 러너의 subprocess 순찰 4종 (world_pulse_health 에서 분리, 2026-10-26 — 1500줄 규칙)

- _run_import_coverage: 의존성 커버리지(§1F, scripts/check_import_coverage.py)
- _run_playwright_browsers: playwright 브라우저 주소 정합(§1G)
- _run_silent_failure_regression: 침묵-실패 회귀 스위트(§1E)
- _run_red_drift: 미커밋 순찰(§1H, scripts/check_red_drift.py)
모두 subprocess(라이브 프로세스 무접촉)이며 self_checks 형식의 행 하나를 돌려준다.
호출자는 world_pulse_health.run_ibl_health_check 하나다.
"""
import sys
import time as _time
from pathlib import Path
from typing import Dict

def source_check_context(root=None):
    """정본 검사 입력과 자식 환경. 실행 세대에는 개발 시험·git 재고가 없다.

    검사 인터프리터는 호출자의 것을 유지하지만 코드 경로는 정본 한 벌로 맞춘다.
    실행 중 워커의 신원/제어 권한은 검사 자식에게 넘기지 않는다.
    """
    import os
    from runtime_utils import get_source_root
    root = Path(root) if root is not None else get_source_root()
    env = dict(os.environ)
    for key in ("INDIEBIZ_MANAGED_WORKER", "INDIEBIZ_RUNTIME_GENERATION",
                "INDIEBIZ_RUNTIME_DIGEST", "INDIEBIZ_RUNTIME_CONTROL", "INDIEBIZ_RUNTIME_PARENT"):
        env.pop(key, None)
    env.update(INDIEBIZ_CODE_ROOT=str(root), INDIEBIZ_SOURCE_ROOT=str(root))
    return root, env


def _run_import_coverage(_root) -> Dict:
    """의존성 커버리지 순찰(§1F) — scripts/check_import_coverage.py 를 1회 실행.

    계약: 마지막 줄 '@@IMPORT_COVERAGE_JSON@@ {…}' (ibl_health_check 의
    @@HEALTH_JSON@@ 과 동형). rc·마커 부재·파싱 실패는 전부 명시적 fail —
    검사기가 죽었는데 옛 GREEN 이 남는 침묵 실패를 만들지 않는다.
    """
    import subprocess
    import json as _json
    key = {"node": "__static__", "action": "import_coverage", "response_ms": 0}
    script = _root / "scripts" / "check_import_coverage.py"
    if not script.exists():
        return {**key, "success": False, "data_quality": "error",
                "error_message": "scripts/check_import_coverage.py 없음"}
    try:
        proc = subprocess.run([sys.executable, str(script), "--venv", sys.executable], cwd=str(_root),
                              capture_output=True, text=True, timeout=600,
                              env=source_check_context(_root)[1])
    except Exception as e:
        return {**key, "success": False, "data_quality": "error",
                "error_message": f"실행 실패: {str(e)[:150]}"}
    marker = None
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith("@@IMPORT_COVERAGE_JSON@@"):
            marker = line[len("@@IMPORT_COVERAGE_JSON@@"):].strip()
            break
    if marker is None:
        tail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[-180:]
        return {**key, "success": False, "data_quality": "error",
                "error_message": f"요약 마커 없음(rc={proc.returncode}): {tail}"}
    try:
        s = _json.loads(marker)
    except Exception as e:
        return {**key, "success": False, "data_quality": "error",
                "error_message": f"요약 JSON 파싱 실패: {str(e)[:120]}"}
    ok = bool(s.get("ok"))
    if ok:
        return {**key, "success": True, "data_quality": "ok", "error_message": None}
    names = ", ".join(f.get("name", "?") for f in (s.get("failures") or [])[:6])
    return {**key, "success": False, "data_quality": "dependency_missing",
            "error_message": f"미선언/파손 의존성 {len(s.get('failures') or [])}건: {names}"[:220]}


def _run_playwright_browsers(_root) -> Dict:
    """playwright 브라우저 주소 순찰(§1G) — scripts/check_playwright_browsers.py 1회 실행.

    계약: 마지막 줄 '@@PLAYWRIGHT_BROWSERS_JSON@@ {…}' (§1F 와 동형). rc 는 보지 않고
    요약 JSON 의 ok 를 본다 — 마커 부재·파싱 실패는 명시적 fail(검사기가 죽었는데 옛
    GREEN 이 남는 침묵 실패를 만들지 않는다). playwright 미설치는 이 점검의 소관이
    아니므로(§1F 의존성 감사가 본다) 통과시킨다.

    ★sys.executable 로 도는 것이 핵심: '어느 playwright 가 어느 빌드를 기대하는가' 는
    백엔드가 실제로 쓰는 그 인터프리터에서만 참이다.
    """
    import subprocess
    import json as _json
    key = {"node": "__static__", "action": "playwright_browsers", "response_ms": 0}
    script = _root / "scripts" / "check_playwright_browsers.py"
    if not script.exists():
        return {**key, "success": False, "data_quality": "error",
                "error_message": "scripts/check_playwright_browsers.py 없음"}
    try:
        proc = subprocess.run([sys.executable, str(script), "--json"], cwd=str(_root),
                              capture_output=True, text=True, timeout=120)
    except Exception as e:
        return {**key, "success": False, "data_quality": "error",
                "error_message": f"실행 실패: {str(e)[:150]}"}
    marker = None
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith("@@PLAYWRIGHT_BROWSERS_JSON@@"):
            marker = line[len("@@PLAYWRIGHT_BROWSERS_JSON@@"):].strip()
            break
    if marker is None:
        tail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[-180:]
        return {**key, "success": False, "data_quality": "error",
                "error_message": f"요약 마커 없음(rc={proc.returncode}): {tail}"}
    try:
        s = _json.loads(marker)
    except Exception as e:
        return {**key, "success": False, "data_quality": "error",
                "error_message": f"요약 JSON 파싱 실패: {str(e)[:120]}"}
    if s.get("ok"):
        return {**key, "success": True, "data_quality": "ok", "error_message": None}
    return {**key, "success": False, "data_quality": "browser_missing",
            "error_message": (s.get("note") or
                              f"기대 빌드 없음: {', '.join(s.get('missing') or [])}")[:220]}


def _run_silent_failure_regression(_root) -> Dict:
    """침묵-실패 회귀 순찰(§1E) — 현행 언어·도구 회귀 파일을 백엔드 인터프리터로 실행해 한 항목으로 기록.

    성공=모든 스위트 rc 0. 실패 시 어느 파일의 어떤 케이스인지 출력 꼬리를 동반한다.
    """
    import subprocess
    suites = ["backend/test_ibl_v2_core.py", "backend/test_ibl_silent_failures.py",
              "backend/test_pipe_currency_failures.py"]
    t0 = _time.time()
    for rel in suites:
        script = _root / rel
        if not script.exists():
            return {"node": "__static__", "action": "silent_failure_regression",
                    "success": False, "response_ms": 0, "data_quality": "error",
                    "error_message": f"{rel} 없음"}
        try:
            proc = subprocess.run([sys.executable, "-m", "pytest", str(script)], cwd=str(_root),
                                  capture_output=True, text=True, timeout=180,
                                  env=source_check_context(_root)[1])
        except Exception as e:
            return {"node": "__static__", "action": "silent_failure_regression",
                    "success": False, "response_ms": int((_time.time() - t0) * 1000),
                    "data_quality": "error",
                    "error_message": f"{rel} 실행 실패: {str(e)[:150]}"}
        if proc.returncode != 0:
            tail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[-200:]
            return {"node": "__static__", "action": "silent_failure_regression",
                    "success": False, "response_ms": int((_time.time() - t0) * 1000),
                    "data_quality": "regression_failure",
                    "error_message": f"{Path(rel).name} rc={proc.returncode}: {tail}"}
    return {"node": "__static__", "action": "silent_failure_regression",
            "success": True, "response_ms": int((_time.time() - t0) * 1000),
            "data_quality": "ok", "error_message": None}


def _run_red_drift(_root) -> Dict:
    """미커밋 순찰(§1H, 2026-08-18·12-03 개정) — 확정 없이 오래 떠 있는 몸의 코드 변경 가시화.

    정본을 고치는 손은 여럿이다(턴의 파일 도구·턴이 돌린 셸·바깥 개발 세션). 셸과 바깥 세션의 변경은
    누구의 것인지 알 수 없어 그대로 남는다. 차단은 원리적으로 불가 — 그래서 **가시성**만 맡는다.

    신호는 git 이 낸다: 미커밋 backend/*.py + `.worktrees/` 의 옛 사본 잔재.
    작업 중(24시간 이내)은 통과, 방치는 실패. 커밋(=확정)하면 저절로 해소된다.
    """
    import subprocess
    script = _root / "scripts" / "check_red_drift.py"
    if not script.exists():
        return {"node": "__static__", "action": "red_drift", "success": False,
                "response_ms": 0, "data_quality": "error",
                "error_message": "scripts/check_red_drift.py 없음"}
    t0 = _time.time()
    try:
        proc = subprocess.run([sys.executable, str(script)], cwd=str(_root),
                              capture_output=True, text=True, timeout=120,
                              env=source_check_context(_root)[1])
    except Exception as e:
        return {"node": "__static__", "action": "red_drift", "success": False,
                "response_ms": int((_time.time() - t0) * 1000), "data_quality": "error",
                "error_message": f"실행 실패: {str(e)[:150]}"}
    ms = int((_time.time() - t0) * 1000)
    if proc.returncode == 0:
        return {"node": "__static__", "action": "red_drift", "success": True,
                "response_ms": ms, "data_quality": "ok", "error_message": None}
    # 방치 항목 요약 — 어느 파일이 확정 없이 떠 있는지가 곧 진단이다.
    stale = [l.strip() for l in (proc.stdout or "").splitlines() if "‼ 방치" in l]
    note = " / ".join(stale)[:220] or ((proc.stdout or proc.stderr or "").strip()[-220:])
    return {"node": "__static__", "action": "red_drift", "success": False,
            "response_ms": ms, "data_quality": "uncommitted_stale", "error_message": note}


def body_fixture_sweep(per_call_s: int = 90) -> list:
    """점검 스크립트를 돌릴 수 없는 몸(폰 — 별도 파이썬 프로세스도 scripts/ 도 없다)의 자가점검.

    이 몸의 사전(data/ibl_nodes.yaml)에서 부작용 없는 액션의 fixture 를 엔진에서 직접 한 번씩
    실행하고 self_checks 행으로 돌려준다(2026-12-09: 폰 [sense:self_check] 가 스크립트 부재로
    한 줄 실패만 남기고 아무 어휘도 점검하지 못했다). 한 호출이 멈춰도 다음으로 넘어간다.
    """
    import json
    import yaml
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as _Timeout
    from runtime_utils import get_data_path
    nodes = (yaml.safe_load((get_data_path() / "ibl_nodes.yaml").read_text(encoding="utf-8")) or {}).get("nodes") or {}
    from system_tools import _execute_ibl_unified
    from thread_context import actor_context

    def run(code):
        with actor_context(agent_id="self_check"):
            return _execute_ibl_unified({"code": code, "edition": 2}, ".", agent_id="self_check")

    rows = []
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="body-self-check")
    try:
        for node, cfg in nodes.items():
            for action, spec in ((cfg or {}).get("actions") or {}).items():
                code = (spec or {}).get("fixture")
                if not code or (spec or {}).get("side_effect"):
                    continue
                started = _time.time()
                try:
                    out = pool.submit(run, code).result(timeout=per_call_s)
                    out = json.loads(out) if isinstance(out, str) else out
                    ok = bool(isinstance(out, dict) and out.get("success", out.get("ok")))
                    error = "" if ok else str((out or {}).get("error") or
                                              ((out or {}).get("diagnostic") or {}).get("message") or out)[:220]
                except _Timeout:
                    ok, error = False, f"{per_call_s}초 안에 끝나지 않음"
                except Exception as exc:
                    ok, error = False, f"{type(exc).__name__}: {exc}"[:220]
                rows.append({"node": node, "action": action, "success": ok,
                             "response_ms": int((_time.time() - started) * 1000),
                             "data_quality": "ok" if ok else "error", "error_message": error})
    finally:
        pool.shutdown(wait=False)
    return rows
