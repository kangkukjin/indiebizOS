"""R1 실제 프로세스 장애 시험. 임시 코드/데이터, loopback, 로컬 효과 파일만 사용한다."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from restart_process import ProcessAdapter, alive, controller_presence, identity, signal_owned, tree
from restart_protocol import atomic_json, code_manifest, control_dir, read_json, request

pytestmark = pytest.mark.system

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('force', [False, True])
@pytest.mark.parametrize('phase', ['open', 'birth', 'status', 'signal'])
def test_signal_owned_tolerates_process_exit_race(monkeypatch, force, phase):
    import restart_process as owner
    calls = []
    def observe(current):
        calls.append(current)
        if phase == current:
            raise owner.psutil.NoSuchProcess(123)
    class Process:
        def __init__(self, pid):
            assert pid == 123
            observe('open')
        def create_time(self):
            observe('birth')
            return 7
        def status(self):
            observe('status')
            return 'running'
        def kill(self):
            assert force
            observe('signal')
        def terminate(self):
            assert not force
            observe('signal')
    monkeypatch.setattr(owner.psutil, 'Process', Process)
    monkeypatch.setattr(owner, '_birth_time', lambda proc: proc.create_time())
    signal_owned({'pid': 123, 'born': 7}, force=force)
    assert calls == ['open', 'birth', 'status', 'signal'][:calls.index(phase) + 1]


@pytest.mark.parametrize('force', [False, True])
def test_signal_owned_keeps_permission_failure_visible(monkeypatch, force):
    import restart_process as owner
    class Process:
        def __init__(self, pid):
            self.pid = pid
        def status(self):
            return 'running'
        def kill(self):
            raise owner.psutil.AccessDenied(self.pid)
        terminate = kill
    monkeypatch.setattr(owner.psutil, 'Process', Process)
    monkeypatch.setattr(owner, '_birth_time', lambda proc: 7)
    with pytest.raises(owner.psutil.AccessDenied):
        signal_owned({'pid': 123, 'born': 7}, force=force)


SERVER = '''
import asyncio, os, time
from pathlib import Path
from fastapi import FastAPI
if os.environ.get("FAIL_BOOT"):
    raise RuntimeError("injected boot failure")
import runtime_work
runtime_work.install(os.environ["INDIEBIZ_RUNTIME_GENERATION"])
runtime_work.install_worker_tracking()
import boot_status
for phase in ("boot", "lifespan"):
    boot_status.record(phase, True)
from api_runtime import router, RuntimeAdmission
app = FastAPI()
app.include_router(router)
app.add_middleware(RuntimeAdmission)
@app.post("/work")
async def run(seconds: float = 0.1):
    await asyncio.to_thread(time.sleep, seconds)
    with open(Path(os.environ["INDIEBIZ_BASE_PATH"]) / "effects", "a") as out:
        out.write("done\\n")
    return {"finished": True}
@app.post("/process")
async def tool_process():
    import subprocess, sys
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    return {"pid": child.pid}
@app.post("/daemon")
async def tool_daemon(marker: str, linger: float = 0.7):
    import subprocess, sys
    # linger=0 이면 도구가 추적기의 0.2초 관측 주기보다 먼저 끝난다(자손은 트리에서 사라진다).
    spawn = ("import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', "
             "'import time; time.sleep(60)', sys.argv[1]], start_new_session=True); time.sleep(float(sys.argv[2]))")
    tool = subprocess.Popen([sys.executable, "-c", spawn, marker, str(linger)])
    return {"pid": tool.pid}
@app.get("/health")
async def health(): return {"status": "healthy", "live_turns": []}
@app.post("/resident")
def resident():
    import subprocess, sys
    with runtime_work.service_scope(own_processes=True):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    return {"pid": child.pid}
import uvicorn
uvicorn.run(app, host="127.0.0.1", port=int(os.environ["INDIEBIZ_API_PORT"]),
            log_level="error", proxy_headers=False)
'''
RUNNER = '''
import os, sys
sys.path.insert(0, sys.argv[2])
import boot_paths
from restart_controller import Controller
ctl = Controller(sys.argv[1], sys.argv[1])
def fault(edge, phase):
    if ((ctl.home / "requests/fault.json").exists() and edge == os.environ.get("FAULT_EDGE")
            and phase == os.environ.get("FAULT_PHASE")):
        os._exit(77)
ctl.fault = fault
raise SystemExit(ctl.run(start=True))
'''


def eventually(fn, timeout=15):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = fn()
            if last:
                return last
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(0.05)
    raise AssertionError(f"condition timed out: {last}")


@pytest.fixture
def runtime(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    backend = tmp_path / "backend"
    (backend / "base").mkdir(parents=True)
    shutil.copy(ROOT / "backend/base/restart_child.py", backend / "base/restart_child.py")
    backend.joinpath("boot_paths.py").write_text(
        "import sys\n" + "\n".join(f"sys.path.insert(0, {str(ROOT / 'backend' / d)!r})"
                                  for d in ("", "base", "datastore", "services", "surface")))
    backend.joinpath("api.py").write_text(SERVER)
    runner = tmp_path / "runner.py"
    runner.write_text(RUNNER)
    processes = []
    env = dict(os.environ, INDIEBIZ_API_PORT=str(port), INDIEBIZ_PRODUCTION="1")
    log = (tmp_path / "controller.log").open("ab")
    def launch(**fault):
        proc = subprocess.Popen([sys.executable, str(runner), str(tmp_path), str(ROOT / "backend")],
                                env=dict(env, **fault), stdout=log, stderr=log)
        processes.append(proc)
        return proc
    def state():
        return read_json(control_dir(tmp_path) / "state.json", {})
    launch()
    eventually(lambda: state().get("phase") == "ACTIVE")
    yield tmp_path, port, launch, state
    atomic_json(tmp_path / "data/.intentional_shutdown", {})
    try:
        if any(p.poll() is None for p in processes):
            eventually(lambda: state().get("phase") == "STOPPED")
    finally:
        s = state()
        for worker in (control_dir(tmp_path) / "workers").glob("*.json"):
            ident = read_json(worker)
            if ident:
                signal_owned(ident, force=True)
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
        log.close()


def http(port, path, *, token=None, parent=None, payload=None, timeout=3, extra=None):
    headers = dict(extra or {})
    if token:
        headers["X-Runtime-Control"] = token
    if parent:
        headers["X-Runtime-Parent"] = parent
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as response:
        return json.load(response)


def test_idle_anyio_and_resident_process_allow_restart_and_are_reaped(runtime):
    base, port, _, state = runtime
    initial = state()
    child = identity(http(port, "/resident", payload={})["pid"])
    snap = ProcessAdapter(base, base, port).status(initial)
    assert snap["active_roots"] == snap["active_children"] == snap["pending_finalizers"] == 0
    assert alive(child)
    request(base, "idle-resident-test", request_id="resident", policy={"drain_timeout_s": 2, "force": False})
    eventually(lambda: state().get("phase") == "ACTIVE" and state()["generation"] != initial["generation"])
    assert not alive(child)
    assert read_json(control_dir(base) / "results/resident.json")["outcome"] == "restarted"


@pytest.mark.parametrize("clock_shift", [-2, 2])
def test_clock_correction_preserves_worker_and_child_ownership(runtime, monkeypatch, clock_shift):
    """실제 시계는 건드리지 않고 장수 제어자가 보는 NTP 보정만 주입한다."""
    _psosx = pytest.importorskip("psutil._psosx", exc_type=ImportError)
    if not hasattr(_psosx, "INIT_BOOT_TIME"):
        pytest.skip("시계 보정 전 psutil 버전")

    base, port, _, state = runtime
    before = state()
    child = identity(http(port, "/process", payload={})["pid"])
    monkeypatch.setattr(_psosx, "INIT_BOOT_TIME", _psosx.boot_time() + clock_shift)

    assert identity(before["worker"]["pid"])["born"] == before["worker"]["born"]
    assert alive(before["worker"])
    members = tree(before["worker"])
    assert child in members and before["worker"] in members
    adapter = ProcessAdapter(base, base, port)
    adapter.stop({"stop_tree": [dict(child, born=child["born"] - 1)]}, force=True)
    assert alive(child), "PID가 재사용된 영수증은 여전히 거절해야 한다"
    adapter.stop({"stop_tree": [child]}, force=True)
    eventually(lambda: adapter.stopped({"stop_tree": [child]}))
    assert alive(before["worker"])


def test_real_timeout_drain_and_identical_request_after_controller_restart(runtime):
    base, port, launch, state = runtime
    initial = state()
    with pytest.raises(TimeoutError):
        http(port, "/work?seconds=1", payload={}, timeout=0.05)
    req = request(base, "test-timeout", request_id="one")
    # 표면 연결이 끊겨도 실제 작업은 남는다. 작업 종료 뒤에만 옛 워커를 멈춘다.
    adapter = ProcessAdapter(base, base, port)
    snap = adapter.status(initial)
    assert snap["active_roots"] + snap["active_children"] > 0
    eventually(lambda: state().get("phase") == "ACTIVE" and state().get("generation") != initial["generation"])
    assert (base / "effects").read_text().splitlines() == ["done"]
    generation = state()["generation"]
    ctl_identity = state()["controller"]
    signal_owned(ctl_identity, force=True)
    eventually(lambda: not alive(ctl_identity))
    launch()
    request(base, "test-timeout", request_id="one")
    time.sleep(0.8)
    assert state()["generation"] == generation
    assert (base / "effects").read_text().splitlines() == ["done"]


def test_real_controller_killed_pending_request_is_served_after_revival(runtime):
    """2026-10-26 pid 39960: 제어자만 죽고 워커가 남으면 요청이 접수함에 머문다. 판정이 그 상태를
    말해야 하고, 죽음을 넘어 살아 있는 쪽(런처 감시)이 같은 `api.py start` 를 띄우면 그 요청이
    새 세대 없이 입양된 상태에서 처리돼야 한다."""
    base, port, launch, state = runtime
    first = state()
    ident = first["controller"]
    signal_owned(ident, force=True)          # SIGKILL — 종료 기록을 남길 기회가 없는 죽음
    eventually(lambda: not alive(ident))
    presence = controller_presence(base)
    assert presence["verdict"] == "controller_missing" and presence["revive"] is True
    assert presence["worker_alive"] is True and presence["controller_alive"] is False
    assert http(port, "/health")["status"] == "healthy"   # 워커는 멀쩡히 응답한다
    request(base, "edit-while-headless", request_id="headless")
    time.sleep(1.0)
    assert read_json(control_dir(base) / "results/headless.json") is None   # 아무도 처리하지 않는다
    assert state()["generation"] == first["generation"]
    launch()                                 # = 런처 ensureKeeper 가 하는 일: api.py start
    result = eventually(lambda: read_json(control_dir(base) / "results/headless.json"), timeout=40)
    assert result["outcome"] == "restarted"
    eventually(lambda: state().get("phase") == "ACTIVE" and state().get("generation") != first["generation"])
    assert controller_presence(base)["verdict"] == "controller_alive"
    text = (control_dir(base) / "controller.log").read_text(encoding="utf-8")
    assert "종료 기록 없이 사라졌다" in text and f"pid={ident['pid']}" in text
    assert sum(alive(read_json(p)) for p in (control_dir(base) / "workers").glob("*.json")) == 1


def test_real_worker_crash_reaps_orphan_tool_without_replay(runtime):
    base, port, _, state = runtime
    initial = state()
    result = http(port, "/process", payload={})
    child = identity(result["pid"])
    adapter = ProcessAdapter(base, base, port)
    eventually(lambda: adapter.status(initial).get("active_children", 0) > 0)
    signal_owned(initial["worker"], force=True)
    eventually(lambda: state().get("phase") == "ACTIVE" and state().get("generation") != initial["generation"])
    assert not alive(child)
    assert state()["last_result"]["effect_unknown"]
    assert not list((control_dir(base) / "requests").glob("*.json"))
    assert not (base / "effects").exists()


def test_declared_daemon_is_adopted_but_undeclared_leftover_still_blocks(runtime):
    """adb 서버 부류(2026-10-11): 도구가 띄운 상주 데몬은 선언된 것만 drain 에서 빠진다."""
    import psutil
    base, port, _, state = runtime
    initial = state()
    adapter = ProcessAdapter(base, base, port)
    # 실행 파일 이름은 OS 가 보고하는 argv[0] 기준(맥 프레임워크 빌드는 python3 가 아니라 Python).
    name = Path(psutil.Process().cmdline()[0]).name
    (base / "data/lifecycle_policy.yaml").write_text(
        f"adopted_daemons:\n  - name: {name}\n    argv: [declared-daemon]\n")

    def spawn(marker, linger=0.7):
        tool = http(port, f"/daemon?marker={marker}&linger={linger}", payload={})["pid"]
        proc = eventually(lambda: [p for p in psutil.process_iter(["cmdline"])
                                   if p.pid != tool and marker in (p.info["cmdline"] or [])[3:4]])[0]
        return tool, identity(proc.pid)

    daemons = []
    try:
        tool, leftover = spawn("undeclared-leftover")
        daemons.append(leftover)
        eventually(lambda: not psutil.pid_exists(tool) or psutil.Process(tool).status() == psutil.STATUS_ZOMBIE)
        time.sleep(0.6)
        assert adapter.status(initial)["active_children"] == 1
        signal_owned(leftover, force=True)
        eventually(lambda: adapter.status(initial)["active_children"] == 0)

        # 도구가 관측 주기 안에 끝나도 떨어져 나간 자손은 환경 표식으로 찾아 센다.
        tool, stray = spawn("fast-exit-leftover", linger=0)
        daemons.append(stray)
        eventually(lambda: not psutil.pid_exists(tool) or psutil.Process(tool).status() == psutil.STATUS_ZOMBIE)
        time.sleep(0.6)
        assert adapter.status(initial)["active_children"] == 1
        stray_receipt = control_dir(base) / "processes" / f"{initial['generation']}-{tool}.json"
        assert stray in read_json(stray_receipt)["members"]
        signal_owned(stray, force=True)
        eventually(lambda: adapter.status(initial)["active_children"] == 0)
        # 구성원이 모두 끝난 영수증은 남지 않는다(지우는 곳이 없어 36만 개가 쌓였다, 2026-12-23).
        eventually(lambda: not stray_receipt.exists())

        # 같은 빠른 종료에서도 선언된 데몬은 입양된다.
        tool, daemon = spawn("declared-daemon", linger=0)
        daemons.append(daemon)
        eventually(lambda: adapter.status(initial)["active_children"] == 0)
        receipt = read_json(control_dir(base) / "processes" / f"{initial['generation']}-{tool}.json")
        assert daemon in receipt["adopted"] and daemon not in receipt["members"]
        request(base, "adopted-daemon-test", request_id="adopted", policy={"drain_timeout_s": 2, "force": False})
        eventually(lambda: state().get("phase") == "ACTIVE" and state()["generation"] != initial["generation"])
        assert read_json(control_dir(base) / "results/adopted.json")["outcome"] == "restarted"
        assert alive(daemon)
    finally:
        for ident in daemons:
            signal_owned(ident, force=True)


def test_receipts_without_a_living_member_are_swept(tmp_path):
    """워커가 죽어 지우지 못한 영수증과 옛 세대의 영수증은 다음 워커가 걷는다. 살아 있는 것이 적힌 영수증은 남는다."""
    import runtime_work
    folder = control_dir(tmp_path) / "processes"
    folder.mkdir(parents=True)
    me = identity(os.getpid())
    gone = {"pid": me["pid"], "born": me["born"] - 1000.0}     # 같은 pid 의 다른 출생 = 이미 끝난 프로세스
    atomic_json(folder / "old-1.json", {"generation": "old", "members": [gone]})
    atomic_json(folder / "old-2.json", {"generation": "old", "members": [gone], "adopted": [gone]})
    atomic_json(folder / "now-3.json", {"generation": "now", "members": [me]})
    atomic_json(folder / "old-4.json", {"generation": "old", "members": [gone], "adopted": [me]})   # 입양 데몬이 살아 있다
    (folder / "old-5.json").write_text("{깨진 기록")
    assert runtime_work.sweep_receipts(tmp_path) == 2
    assert sorted(p.name for p in folder.iterdir()) == ["now-3.json", "old-4.json", "old-5.json"]
    assert runtime_work.sweep_receipts(tmp_path / "없는 몸") == 0


def test_real_auth_and_pid_reuse(runtime):
    base, port, launch, state = runtime
    s = state()
    for headers in ({}, {"X-Runtime-Control": s["control_token"], "X-Forwarded-For": "127.0.0.1"},
                    {"X-Runtime-Control": s["control_token"], "Forwarded": "for=127.0.0.1"}):
        with pytest.raises(urllib.error.HTTPError) as error:
            http(port, "/runtime/status", extra=headers)
        assert error.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as error:
        http(port, "/runtime/drain", token=s["control_token"], payload={"generation": "old"})
    assert error.value.code == 409
    wrong_identity = dict(s["worker"], born=s["worker"]["born"] - 1)
    signal_owned(wrong_identity, force=True)
    assert alive(s["worker"])


@pytest.mark.parametrize("edge", ["before", "after"])
@pytest.mark.parametrize("phase", ["CHECKING", "DRAINING", "STOPPING", "STARTING", "ACTIVE", "RECOVERING", "FAILED", "STOPPED"])
def test_real_controller_death_at_transition(runtime, edge, phase):
    base, port, launch, state = runtime
    first = state()
    ident = first["controller"]
    signal_owned(ident, force=True)
    eventually(lambda: not alive(ident))
    injected = launch(FAULT_EDGE=edge, FAULT_PHASE=phase,
                      FAIL_BOOT="1" if phase in {"RECOVERING", "FAILED"} else "")
    request(base, "fault-test", request_id="fault")
    if phase == "STOPPED":
        atomic_json(base / "data/.intentional_shutdown", {})
    eventually(lambda: injected.poll() is not None)
    assert injected.returncode == 77
    if phase in {"FAILED", "STOPPED"} and edge == "after":
        # 완료된 FAILED/STOPPED는 start가 아닌 serve로 읽어야 명시 재시도가 섞이지 않는다.
        return
    launch()
    if phase == "STOPPED":
        eventually(lambda: state().get("phase") == "STOPPED")
        return
    if phase in {"RECOVERING", "FAILED"}:
        eventually(lambda: state().get("phase") == "FAILED")
        return
    eventually(lambda: state().get("phase") == "ACTIVE" and state().get("generation") != first["generation"])
    current = state()["generation"]
    request(base, "fault-test", request_id="fault")
    time.sleep(0.6)
    assert state()["generation"] == current
    assert sum(alive(read_json(p)) for p in (control_dir(base) / "workers").glob("*.json")) == 1


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


def test_native_cmdline_error_never_adopts_an_owned_process(monkeypatch):
    import restart_process as module
    class Process:
        def cmdline(self):
            raise SystemError('proc_cmdline returned an exception')
    monkeypatch.setattr(module.psutil, 'Process', lambda pid: Process())
    monkeypatch.setattr(module, '_birth_time', lambda process: 1)
    assert not module._is_adopted({'pid': 123, 'born': 1}, [('adb', ['server'])])


@pytest.mark.parametrize('argv, adopted', [
    (['/opt/jdk/bin/java', '--add-opens=java.base/java.util=ALL-UNNAMED', '-cp', 'gradle-daemon-main.jar',
      'org.gradle.launcher.daemon.bootstrap.GradleDaemon', '8.9'], True),
    (['C:/jdk/bin/java.exe', '-cp', 'kotlin-compiler.jar', 'org.jetbrains.kotlin.daemon.KotlinCompileDaemon',
      '--daemon-runFilesPath', 'x'], True),
    # gradlew 클라이언트(빌드 그 자체)는 도구의 일이다 — 끝날 때까지 센다.
    (['/opt/jdk/bin/java', '-classpath', 'gradle-wrapper.jar', 'org.gradle.wrapper.GradleWrapperMain',
      ':app:assembleArm64Debug'], False),
    # 2026-12-25: 에이전트 턴이 켠 Colima 가상머신이 세대 교체를 붙들던 부류. 켜는 명령 자체는 센다.
    (['/opt/lima/bin/limactl', 'hostagent', '--pidfile', 'ha.pid', 'colima-indiebiz-office'], True),
    (['/opt/lima/bin/limactl', 'usernet', '-p', 'usernet_user-v2.pid'], True),
    (['/opt/lima/bin/limactl', 'start', '--tty=false', 'colima-indiebiz-office'], False),
    # 로컬 모델 서버: 상주 꼴만 뺀다.
    (['./llama.cpp/llama-server', '-m', 'x.gguf', '--sleep-idle-seconds', '1800'], True),
    (['./llama.cpp/llama-server', '-m', 'x.gguf'], False),
])
def test_policy_adopts_resident_daemons_but_not_the_work(monkeypatch, argv, adopted):
    """2026-12-09: 폰 앱 빌드가 남긴 Gradle·Kotlin 데몬이 몇 시간 재기동을 붙들던 부류."""
    import restart_process as module
    class Process:
        def cmdline(self):
            return argv
    monkeypatch.setattr(module.psutil, 'Process', lambda pid: Process())
    monkeypatch.setattr(module, '_birth_time', lambda process: 1)
    rules = module.adopted_daemons(ROOT)
    assert module._is_adopted({'pid': 123, 'born': 1}, rules) is adopted
