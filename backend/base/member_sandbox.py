"""회원 Python 전용 일회성 Linux 컨테이너. 호스트 디렉터리와 환경을 공유하지 않는다."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

IMAGE_RECIPE = "4f2f6d0509d445de1af7a021525d30289d51c15f000d099615476f3b3fc98a0e"
MAX_FILES = 16
MAX_BYTES = 32 * 1024 * 1024
MAX_VALUE = 256 * 1024
_SLOTS = threading.BoundedSemaphore(2)


class SandboxError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def image_pin():
    from runtime_utils import get_base_path
    return get_base_path() / "data/member_python" / (IMAGE_RECIPE + ".json")


def validate_image(value):
    if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise ValueError("회원 Python 이미지 ID 오류")
    return value


def image_id():
    try:
        path = image_pin()
        if path.is_symlink() or path.stat().st_size > 512:
            raise ValueError
        pin = json.loads(path.read_bytes())
        if pin["recipe"] != IMAGE_RECIPE:
            raise ValueError
        return validate_image(pin["image"])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise SandboxError("capability", "본체 관리자가 scripts/build_member_python.py로 회원 Python을 준비해야 합니다") from exc


# PID 1의 수명도 제한한다. 작업자가 보낸 바이트는 이 코드의 응답까지 포함해 전부
# 신뢰하지 않는다. 파일은 단일 이름과 base64만 전달한다(호스트에서 압축 해제 금지).
_WORKER = r'''
import base64, json, os, signal, socket, stat, subprocess, sys
from pathlib import Path

def fail(kind, message):
    print(json.dumps({"error": str(message)[-4096:], "kind": kind}))
    sys.exit(0)

def alarm(*_):
    os._exit(124)

signal.signal(signal.SIGALRM, alarm)
signal.alarm(40)
def limit(name):
    return Path("/sys/fs/cgroup", name).read_text().strip()

cpu, period = limit("cpu.max").split()
status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
if (cpu == "max" or int(cpu) > int(period) or int(limit("memory.max")) > 402653184
        or int(limit("pids.max")) > 32 or int(status["Seccomp"]) != 2
        or not os.statvfs("/").f_flag & os.ST_RDONLY or any(name != "lo" for _, name in socket.if_nameindex())
        or int(limit("memory.swap.max")) != 0
        or int(status["NoNewPrivs"]) != 1 or int(status["CapEff"], 16) or os.getuid() == 0):
    fail("capability", "격리 자원 제한 확인 실패")
request = json.load(sys.stdin)
root = Path("/work")
entry = root / "data/scripts/main.py"
entry.parent.mkdir(parents=True)
entry.write_text(request["source"], encoding="utf-8")
for name, encoded in request["files"].items():
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as f:
        f.write(base64.b64decode(encoded, validate=True))
out = root / "out"
out.mkdir(exist_ok=True)
result = Path("/tmp/result.json")
env = {"HOME": "/tmp", "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
       "INDIEBIZ_SCRIPT_RESULT": str(result), "INDIEBIZ_MEMBER_SCRIPT": "1",
       "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
       "MPLBACKEND": "Agg", "MPLCONFIGDIR": "/tmp/matplotlib", "KOREAN_FONT": "/opt/NanumGothic.ttf"}
with open("/tmp/stdout", "w+b") as stdout, open("/tmp/stderr", "w+b") as stderr:
    try:
        child = subprocess.run([sys.executable, "-I", "-B", str(entry)],
            input=json.dumps(request["args"], ensure_ascii=False).encode(),
            env=env, stdout=stdout, stderr=stderr, timeout=request["seconds"])
    except subprocess.TimeoutExpired:
        fail("timeout", "Python 실행 시간 초과")
    if child.returncode:
        stream = stderr if stderr.tell() else stdout
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 3900))
        fail("script", "exit=%s\n%s" % (child.returncode, stream.read(3900).decode(errors="replace")))
    stdout.seek(0)
    value = stdout.read(262145)
    from_file = result.exists() and not request["registered"]
    if from_file:
        if not stat.S_ISREG(result.lstat().st_mode):
            fail("result", "일반 JSON 파일이 필요합니다")
        with result.open("rb") as f:
            value = f.read(262145)
    if len(value) > 262144:
        fail("limit", "값이 256 KiB를 넘습니다. 큰 자료는 out/ 파일로 저장하세요")
    if not value.strip():
        fail("result", "결과 없음. JSON을 출력하거나 INDIEBIZ_SCRIPT_RESULT에 쓰세요")
    if from_file:
        try:
            json.loads(value)
        except (ValueError, RecursionError):
            fail("result", "INDIEBIZ_SCRIPT_RESULT 파일이 올바른 JSON이 아닙니다")
if out.is_symlink() or not out.is_dir():
    fail("output", "out/ 폴더가 필요합니다")
files = {}
total = 0
for path in out.iterdir():
    info = path.lstat()
    total += info.st_size
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        fail("output", "out/ 바로 아래 일반 파일만 저장하세요")
    if total > 33554432 or len(files) >= 16:
        fail("limit", "산출물은 최대 16개, 합계 32 MiB입니다")
    files[path.name] = base64.b64encode(path.read_bytes()).decode()
print(json.dumps({"stdout": base64.b64encode(value).decode(), "files": files}, ensure_ascii=False))
'''


def _docker(config):
    # Docker CLI가 사용자 config.json의 프록시(인증정보 포함)를 자동 주입하지 않게 한다.
    cli = shutil.which("docker")
    if not cli and sys.platform == "darwin":
        cli = next((p for p in ("/opt/homebrew/bin/docker", "/usr/local/bin/docker")
                    if Path(p).is_file()), None)
    if not cli:
        raise SandboxError("capability", "본체에 Docker 실행기가 없습니다")
    if sys.platform == "darwin":
        socket = Path.home() / ".colima/indiebiz-office/docker.sock"
        host = "unix://" + str(socket if socket.is_socket() else Path("/var/run/docker.sock"))
    elif os.name == "nt":
        host = "npipe:////./pipe/docker_engine"
    else:
        host = "unix:///var/run/docker.sock"
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "TEMP", "TMP") if k in os.environ}
    return [cli, "--config", config, "--host", host], env


def _run(command, env, payload, stop, seconds):
    """파이프를 계속 비우되 응답 상한 뒤에는 중단한다. CLI 종료와 컨테이너 회수는 별개다."""
    name = "indiebiz-script-" + uuid.uuid4().hex
    argv = command + [
        "run", "--name", name, "--rm", "-i", "--pull=never", "--log-driver=none",
        "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--user=65534:65534", "--cpus=1", "--memory=384m", "--memory-swap=384m",
        "--pids-limit=32", "--ulimit=nofile=128:128", "--ulimit=core=0:0",
        "--ulimit=fsize=33554432:33554432", "--shm-size=1m",
        "--tmpfs=/work:rw,noexec,nosuid,nodev,size=128m,nr_inodes=1024,mode=1777",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=40m,nr_inodes=256,mode=1777",
        "--workdir=/work", image_id(), "/usr/local/bin/python", "-I", "-B", "-c", _WORKER,
    ]
    deadline = time.monotonic() + seconds + 5
    overflow = threading.Event()
    output = bytearray()

    def read():
        while chunk := proc.stdout.read(65536):
            if len(output) + len(chunk) > 46 * 1024 * 1024:
                overflow.set()
                return
            output.extend(chunk)

    def write():
        try:
            with proc.stdin:
                proc.stdin.write(payload)
        except (OSError, ValueError):
            pass

    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env)
    threads = [threading.Thread(target=fn, daemon=True) for fn in (read, write)]
    try:
        for thread in threads:
            thread.start()
        while proc.poll() is None:
            stop()
            if overflow.is_set():
                raise SandboxError("limit", "실행 응답 한도 초과")
            if time.monotonic() >= deadline:
                raise SandboxError("timeout", "격리 실행 시간 초과")
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
        if proc.returncode:
            subprocess.run(command + ["rm", "-f", name], env=env, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for thread in threads:
            thread.join(timeout=2)
        proc.stdout.close()
    if overflow.is_set():
        raise SandboxError("limit", "실행 응답 한도 초과")
    if proc.returncode == 124:
        raise SandboxError("timeout", "격리 실행 시간 초과")
    if proc.returncode:
        raise SandboxError("capability", "본체 격리 실행 실패. 엔진·고정 이미지·메모리 한도를 확인하세요")
    return output


def _decode(raw):
    # 응답 구조는 평평하다. 큰 배열·중첩 객체의 호스트 JSON 복원을 피한다.
    if raw.count(b"{") > 128 or raw.count(b"[") > 128 or raw.count(b",") > 4096:
        raise SandboxError("protocol", "격리 응답 구조 한도 초과")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError
    if "error" in data:
        kind = data.get("kind")
        if kind not in ("timeout", "script", "result", "output", "limit", "capability"):
            raise ValueError
        raise SandboxError(kind, str(data["error"])[:4096])
    value, files = data["stdout"], data["files"]
    value = base64.b64decode(value, validate=True).decode()
    if len(value.encode()) > MAX_VALUE or not isinstance(files, dict):
        raise ValueError
    if len(files) > MAX_FILES:
        raise ValueError
    decoded = {k: base64.b64decode(v, validate=True) for k, v in files.items()}
    if sum(map(len, decoded.values())) > MAX_BYTES:
        raise ValueError
    return value, decoded


def run(source, args, prepare_files, registered, seconds, stop):
    if not _SLOTS.acquire(blocking=False):
        raise SandboxError("busy", "격리 실행기가 바쁩니다. 잠시 뒤 다시 시도하세요")
    try:
        stop()
        files = prepare_files()
        stop()
        return _execute(source, args, files, registered, seconds, stop)
    finally:
        _SLOTS.release()


def _execute(source, args, files, registered, seconds, stop):
    try:
        payload = json.dumps(dict(source=source, args=args, files=files, registered=registered,
                                  seconds=seconds), ensure_ascii=False, allow_nan=False).encode()
        with tempfile.TemporaryDirectory() as empty:
            command, env = _docker(empty)
            raw = _run(command, env, payload, stop, seconds)
        stop()
        return _decode(raw)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SandboxError("capability", "본체 격리 실행기를 사용할 수 없습니다") from exc
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise SandboxError("protocol", "올바른 격리 실행 응답이 없습니다") from exc
