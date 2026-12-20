"""Owner-only ibl-script-session/1 worker for one fresh local kernel per call."""
import base64
import hashlib
import io
import json
import math
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])
    import boot_paths  # noqa: F401

from common.expression_ir import Fault, pack, unpack

PROTOCOL = "ibl-script-session/1"
DRIVER = Path(__file__).with_name("driver.wl")
MIB = 1024 ** 2
SUMMARY = MIB // 2
PART = 8 * MIB
MAX_BYTES = 32 * MIB
SAFE_INT = 2**53 - 1


def digest(data):
    return hashlib.sha256(data).hexdigest()


def executable(name):
    found = shutil.which(name)
    if found and os.path.isabs(found):
        return Path(found).resolve()
    for root in (Path("/usr/local/bin"), Path("/opt/homebrew/bin"),
                 Path("/Applications"), Path.home() / "Applications"):
        for rel in (name, "Wolfram*.app/Contents/MacOS/" + name,
                    "Mathematica*.app/Contents/MacOS/" + name,
                    "Wolfram*.app/Contents/Resources/Wolfram Player.app/Contents/MacOS/" + name,
                    "Wolfram*.app/Contents/Resources/Wolfram Engine.app/Contents/MacOS/" + name):
            for path in sorted(root.glob(rel), reverse=True):
                if path.is_file() and os.access(path, os.X_OK):
                    return path.resolve()
    return None


def encode(data):
    return json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")


def numbers(value):
    """Only explicit, validated base-10 representations become exact WL numbers."""
    if isinstance(value, list):
        return [numbers(x) for x in value]
    if isinstance(value, dict):
        if "$number" not in value:
            return {k: numbers(v) for k, v in value.items()}
        kind = value["$number"]
        extra = {"integer": set(), "rational": {"denominator"},
                 "decimal": {"scale", "precision"}}.get(kind)
        if extra is not None and set(value) == {"$number", "digits"} | extra:
            digits = value["digits"]
            if isinstance(digits, str) and re.fullmatch(r"-?[0-9]{1,4096}", digits):
                if kind == "integer":
                    return value
                if kind == "rational" and isinstance(value["denominator"], str):
                    if re.fullmatch(r"[1-9][0-9]{0,4095}", value["denominator"]):
                        return value
                if kind == "decimal" and all(type(value[k]) is int for k in extra):
                    if abs(value["scale"]) <= 4096 and 1 <= value["precision"] <= 4096:
                        return value
        raise ValueError("잘못된 $number 형식 또는 분모·정밀도")
    if type(value) is int and abs(value) > SAFE_INT:
        return numbers({"$number": "integer", "digits": str(value)})
    if isinstance(value, Decimal):
        t = value.as_tuple()
        return numbers({"$number": "decimal", "digits": ("-" if t.sign else "") +
                        "".join(map(str, t.digits)), "scale": -t.exponent,
                        "precision": len(t.digits)})
    if value is None or type(value) in (str, bool, int, float):
        return value
    raise ValueError("data에는 JSON 값만 허용됩니다.")


def read_file(path, limit):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
        raise ValueError(f"{path.name} 링크·형식·크기 오류")
    with path.open("rb") as stream:
        if not os.path.samestat(st, os.fstat(stream.fileno())):
            raise ValueError("파일 교체 감지")
        blob = stream.read(limit + 1)
    if not blob or len(blob) != st.st_size:
        raise ValueError("비어 있거나 변경된 결과")
    return blob


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("중복 JSON 키")
    return obj


def read_json(path, limit=SUMMARY):
    value = json.loads(read_file(path, limit).decode("utf-8-sig"), object_pairs_hook=unique_keys)
    encode(value)  # reject NaN/Infinity, including exponent overflow
    return value


def validate(result):
    if not isinstance(result, dict) or result.get("version") != 1:
        raise ValueError("driver 응답 판본 오류")
    if not all(isinstance(result.get(k), str) and result[k] for k in ("kernel", "system")):
        raise ValueError("커널 정보 누락")
    if result.get("state") not in ("evaluated", "conditional", "unevaluated"):
        raise ValueError("계산 상태 오류")
    for key in ("exact", "conditions", "unit"):
        if not isinstance(result.get(key), str):
            raise ValueError(key)
    if type(result.get("rowCount")) is not int or result["rowCount"] < len(result.get("items", [])):
        raise ValueError("rowCount")
    if not result["exact"].strip():
        raise ValueError("빈 Result")
    approx = result.get("approx")
    if approx is not None and (type(approx) not in (int, float) or not math.isfinite(approx)):
        raise ValueError("approx")
    for key, cls in (("items", dict), ("checks", bool), ("messages", str)):
        if not isinstance(result.get(key), list) or not all(type(x) is cls for x in result[key]):
            raise ValueError(key)
    if result.get("plot") not in ("none", "failed", "ready") or type(result.get("wxf")) is not bool:
        raise ValueError("파일 상태 오류")
    state = result["state"]
    if state == "evaluated" and result["conditions"]:
        state = "conditional"
    checks = result["checks"]
    if state == "evaluated":
        if False in checks:
            state = "check_failed"
        elif not checks or result["messages"]:
            state = "unverified"
    return {k: result[k] for k in ("exact", "conditions", "unit", "items", "checks", "messages")} | {
        "state": state, "verified": state == "evaluated", "approx": approx,
        "files": [], "file_errors": []}


def drain(stream, tail):
    with stream:
        while block := stream.read(8192):
            tail[:] = (tail + block)[-4096:]


def stop_group(proc):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif proc.poll() is None:
        import psutil
        try:
            for p in psutil.Process(proc.pid).children(recursive=True):
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
        except psutil.NoSuchProcess:
            pass
        proc.kill()
    proc.wait()


def launch(command, folder, timeout):
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL",
           "TMPDIR", "TEMP", "TMP", "SystemRoot", "APPDATA", "LOCALAPPDATA", "USERPROFILE")
           if k in os.environ}
    parent = os.getppid()
    started = time.monotonic()
    proc = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            start_new_session=True)
    tail = bytearray()
    reader = threading.Thread(target=drain, args=(proc.stdout, tail), daemon=True)
    try:
        reader.start()
        while proc.poll() is None:
            if os.getppid() != parent or time.monotonic() - started >= timeout:
                raise Fault("WL_TIMEOUT", "커널 시간 초과 또는 부모 종료", kind="budget")
            try:
                proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                pass
    finally:
        stop_group(proc)
        reader.join(timeout=1)
    return proc.returncode, tail.decode("utf-8", "replace")


class Worker:
    def __init__(self):
        self.driver = read_file(DRIVER, MIB)
        self.environment = {"driverHash": digest(self.driver), "workerHash": digest(Path(__file__).read_bytes())}
        self.receipts = {}
        self.blobs = {}
        self.used = 0

    def attach(self, value, fmt, blob):
        if fmt == "PNG":
            from PIL import Image
            with Image.open(io.BytesIO(blob), formats=["PNG"]) as image:
                if image.width * image.height > 32_000_000:
                    raise ValueError("PNG 픽셀 한도")
                image.load()
        if fmt == "WXF" and not blob.startswith((b"8:", b"8C:")):
            raise ValueError("WXF 헤더 오류")
        if self.used + len(blob) > 64 * MIB:
            raise ValueError("세션 파일 총량 초과")
        whole = digest(blob)
        for offset in range(0, len(blob), PART):
            part = blob[offset:offset + PART]
            token = secrets.token_hex(24)
            self.blobs[token] = part
            self.used += len(part)
            value["files"].append({"id": token, "format": fmt, "bytes": len(part),
                                   "sha256": digest(part), "part": 1 + offset // PART,
                                   "parts": math.ceil(len(blob) / PART),
                                   "totalBytes": len(blob), "totalHash": whole})

    def calculate(self, args):
        program = args["program"].encode("utf-8")
        seconds = args.get("seconds", 60)
        if (not program.strip() or len(program) > MIB or type(seconds) is not int
                or not 1 <= seconds <= 3500 or not isinstance(args["data"], dict)):
            raise Fault("WL_INPUT", "program(1 MiB 이내)·data·seconds(1~3500)를 확인하세요.")
        data = encode(numbers(args["data"]))
        if len(data) > MAX_BYTES:
            raise Fault("WL_INPUT", "data 32 MiB 초과")
        script = executable("wolframscript")
        kernel = executable("WolframKernel") or executable("MathKernel")
        self.run = {**self.environment, "inputHash": digest(data), "programHash": digest(program),
                    "script": str(script or ""), "kernelPath": str(kernel or "")}
        if not script:
            raise Fault("WL_NOT_FOUND", "로컬 WolframScript를 찾지 못했습니다. Mathematica 또는 Wolfram Engine 설치와 활성화를 확인하세요.")
        from filelock import FileLock, Timeout
        try:
            with FileLock(str(Path.home() / ".indiebiz-wolfram.lock"), timeout=0):
                with tempfile.TemporaryDirectory(prefix="indiebiz-wl-") as tmp:
                    folder = Path(tmp)
                    for name, blob in (("driver.wl", self.driver), ("program.wl", program),
                                       ("data.json", data), ("seconds.json", encode({"seconds": seconds}))):
                        (folder / name).write_bytes(blob)
                    cmd = [str(script), "-file", str(folder / "driver.wl"), "-local"]
                    if kernel:
                        cmd.append(str(kernel))
                    self.invoked = True
                    try:
                        code, self.log = launch(cmd, folder, seconds + 15)
                    except OSError as exc:
                        raise Fault("WL_PROCESS", str(exc)) from exc
                    return self.collect(folder, code)
        except Timeout as exc:
            raise Fault("WL_BUSY", "다른 로컬 커널 작업이 실행 중입니다.") from exc

    def collect(self, folder, code):
        path = folder / "result.json"
        if not path.exists():
            if re.search(r"not activated|license (?:error|expired|limit)|no valid (?:wolfram )?license|activation required|not licensed|cannot find a valid password", self.log, re.I):
                raise Fault("WL_LICENSE", "로컬 커널 사용권·활성화 오류")
            raise Fault("WL_PROCESS" if code else "WL_RESULT_MISSING", f"result.json 없음 (exit {code})")
        result = read_json(path)
        if isinstance(result, dict) and result.get("version") == 1 and result.get("failure"):
            reason = result["failure"]
            if reason in ("SYNTAX", "TIMEOUT", "ABORTED", "FAILED", "SHAPE", "DATA", "EXPORT"):
                raise Fault("WL_" + reason, f"Wolfram 계산 실패 ({reason})",
                            partial={"messages": result.get("messages", [])})
        value = validate(result)
        value["run"] = {**self.run, "kernel": result["kernel"], "system": result["system"]}
        if code:
            raise Fault("WL_PROCESS", f"비정상 종료 {code}", partial={**value, "verified": False})
        if result["rowCount"] != len(value["items"]):
            rows = read_file(folder / "rows.json", MAX_BYTES)
            records = json.loads(rows.decode("utf-8-sig"), object_pairs_hook=unique_keys)
            if (not isinstance(records, list) or len(records) != result.get("rowCount")
                    or not all(isinstance(row, dict) for row in records)
                    or records[:len(value["items"])] != value["items"]):
                raise ValueError("분할 표 형식 오류")
            encode(records)
            self.attach(value, "JSON", rows)
            columns = sorted({k for row in records for k in row})
            value.update(verified=False, state="partial", evaluationState=value["state"],
                         rowCount=len(records), truncated=True,
                         columnCount=len(columns), columns=columns[:128])
        for fmt, name, state in (("WXF", "result.wxf", result["wxf"]),
                                 ("PNG", "plot.png", result["plot"])):
            if state == "none":
                continue
            try:
                if not state or state == "failed":
                    raise ValueError("커널 내보내기 실패")
                self.attach(value, fmt, read_file(folder / name, PART if fmt == "PNG" else MAX_BYTES))
            except Exception as exc:
                value["file_errors"].append({"format": fmt, "message": str(exc)[:512]})
        return value

    def request(self, req):
        key = req["id"]
        if key in self.receipts:
            return self.receipts[key]
        start = time.monotonic()
        self.run, self.invoked, self.log = {}, False, ""
        try:
            args = unpack(req["params"])
            if set(args) == {"artifact", "path"} and args["path"].strip():
                blob = self.blobs.get(args["artifact"])
                if blob is None:
                    raise Fault("WL_ARTIFACT", "이 세션의 파일 ID가 아닙니다.")
                reply = {"ok": True, "value": pack(None),
                         "artifact": {"path": args["path"], "base64": base64.b64encode(blob).decode()}}
            elif set(args) in ({"program", "data"}, {"program", "data", "seconds"}):
                reply = {"ok": True, "value": pack(self.calculate(args))}
            else:
                raise Fault("WL_INPUT", "program+data 또는 artifact+path가 필요합니다.")
        except Exception as exc:
            fault = exc if isinstance(exc, Fault) else Fault(
                "WL_RESULT_INVALID" if self.invoked else "WL_INPUT", str(exc)[:1000])
            details = {"run": self.run, "invoked": self.invoked,
                       "effect_status": "unknown" if self.invoked else "none", "log": self.log}
            reply = {"ok": False, "partial": pack(fault.partial),
                     "error": {"code": fault.code, "message": str(fault), "kind": fault.kind,
                               "details": details}}
        reply.update(environment=self.environment, diagnostics=self.log,
                     elapsed_ms=round((time.monotonic() - start) * 1000))
        self.receipts[key] = reply
        return reply


def main():
    init = json.loads(sys.stdin.readline())
    if init.get("protocol") != PROTOCOL or not init.get("owner") or not init.get("generation"):
        raise ValueError(PROTOCOL)
    worker = Worker()
    print(json.dumps({"protocol": PROTOCOL, "ready": True, "environment": worker.environment}), flush=True)
    for line in sys.stdin:
        print(json.dumps(worker.request(json.loads(line)), allow_nan=False), flush=True)


if __name__ == "__main__":
    def terminate(*_):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, terminate)
    main()
