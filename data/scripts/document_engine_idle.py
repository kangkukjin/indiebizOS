"""문서 편집 서버를 안 쓸 때 끈다. stdin JSON {op: status|stop_if_idle, idle_minutes?} → stdout JSON.

가상머신은 회원 Python 격리 실행도 함께 쓰므로 꺼 두지 않는다. 문서 서버 컨테이너만 멈춘 뒤
가상머신을 새로 시작해, 문서 서버가 쓰던 메모리를 본체에 돌려준다(재시작 약 13초).
다시 켜기는 문서 앱의 '편집 서버 시작' 버튼(scripts/manage_document_engine.py start)이 맡는다.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data/part_state/document_engine_idle.json"
PROFILE = "indiebiz-office"
PORT = 8093
# manage_document_engine.py 의 시작 인자와 같다.
START = ["--cpus", "4", "--memory", "6", "--disk", "50", "--vm-type", "vz", "--mount", "none",
         "--activate=false", "--ssh-config=false"]
# 예약 실행이 넘기는 PATH 에는 Homebrew 가 없을 수 있다.
ENV = dict(os.environ, PATH=os.pathsep.join(
    [os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin", "/usr/sbin"]))


def run(*argv, timeout=60, check=True):
    exe = shutil.which(argv[0], path=ENV["PATH"])
    if not exe:
        raise RuntimeError(f"{argv[0]} 실행기가 없습니다")
    r = subprocess.run([exe, *argv[1:]], env=ENV, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{argv[0]} {argv[1]}: {(r.stderr or r.stdout).strip()[-400:]}")
    return r


def docker(*argv, **kw):
    return run("docker", "--context", "colima-" + PROFILE, *argv, **kw)


def connected():
    """편집 창이 열려 있으면 브라우저의 연결이 이 포트에 남아 있다."""
    r = run("lsof", "-nP", f"-iTCP:{PORT}", "-sTCP:ESTABLISHED", "-t", check=False)
    if r.returncode and r.stderr.strip():
        raise RuntimeError("연결 확인 실패: " + r.stderr.strip()[-200:])
    return bool(r.stdout.strip())


def scripts_running():
    return bool(docker("ps", "-q", "--filter", "name=indiebiz-script-").stdout.strip())


def started_at():
    text = docker("inspect", PROFILE, "--format", "{{.State.StartedAt}}").stdout.strip()
    return datetime.fromisoformat(text[:19] + "+00:00").timestamp()


def status():
    if docker("info", timeout=15, check=False).returncode:
        return {"vm": "stopped", "document_server": "stopped", "connected": False}
    names = docker("ps", "--filter", f"name=^{PROFILE}$", "--format", "{{.Names}}").stdout.split()
    return {"vm": "running", "document_server": "running" if PROFILE in names else "stopped",
            "connected": connected()}


def last_connected():
    try:
        return float(json.loads(STATE.read_text())["last_connected"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def stop_if_idle(minutes):
    s = status()
    if s["document_server"] != "running":
        return {**s, "action": "none", "reason": "이미 꺼져 있음"}
    if s["connected"]:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"last_connected": time.time()}))
        return {**s, "action": "none", "reason": "편집 창이 연결돼 있음"}
    idle = (time.time() - max(last_connected(), started_at())) / 60
    if idle < minutes:
        return {**s, "action": "none", "reason": f"마지막 사용 뒤 {idle:.0f}분"}
    if scripts_running():
        return {**s, "action": "none", "reason": "회원 Python 실행 중 — 다음 확인 때 끔"}
    docker("stop", "-t", "60", PROFILE, timeout=90)
    if scripts_running():  # 멈추는 사이 시작된 회원 실행은 끊지 않는다. 서버는 이미 꺼졌다.
        return {**status(), "action": "stopped", "memory_returned": False}
    try:
        run("colima", "stop", PROFILE, timeout=90)
    finally:  # 멈추기가 실패해도 회원 실행을 위해 가상머신은 다시 켠다.
        run("colima", "start", PROFILE, *START, timeout=180)
    return {**status(), "action": "stopped", "memory_returned": True}


def main():
    args = json.loads(sys.stdin.read() or "{}")
    op = args.get("op", "status")
    if sys.platform != "darwin":
        raise RuntimeError("macOS Colima 구성에서만 씁니다")
    if op == "status":
        return status()
    if op == "stop_if_idle":
        minutes = args.get("idle_minutes", 30)
        if type(minutes) not in (int, float) or minutes < 0:
            raise ValueError("idle_minutes는 0 이상의 수입니다")
        return stop_if_idle(minutes)
    raise ValueError("op는 status 또는 stop_if_idle입니다")


if __name__ == "__main__":
    try:
        print(json.dumps({"success": True, **main()}, ensure_ascii=False))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"success": False, "error": str(exc)[-600:]}, ensure_ascii=False))
        sys.exit(1)
