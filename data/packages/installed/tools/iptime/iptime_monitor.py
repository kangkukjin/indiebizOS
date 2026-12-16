"""Mac 로그인 세션에 5분 예약을 등록한다. 자격 증명은 IndieBiz 프로세스만 읽는다."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from iptime_history import INTERVAL, folder, mac, model
from iptime_local import RouterError, profile

LABEL = "local.indiebiz.iptime.history"
AGENT = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
DOMAIN = f"gui/{os.getuid()}"

# 네트워크가 바뀌면 같은 사설 IP가 다른 공유기를 가리킬 수 있다.
# 맥이 방금 확인한 이웃 주소만 전달한다. 암호·쿠키·관리자 이름은 작업 정의에 없다.
SCRIPT = r"""
gateway=$(/usr/sbin/arp -n "$1" | /usr/bin/awk '$3=="at" {print $4; exit}')
case "$gateway" in
    ''|*[!0-9a-fA-F:]*) gateway=unknown ;;
esac
body=$(/usr/bin/printf '%s%s%s' "$2" "$gateway" "$3")
exec /usr/bin/curl -q --noproxy '*' --fail --silent --max-time 45 --output /dev/null \
    -H 'Content-Type: application/json' --data-binary "$body" http://127.0.0.1:8765/ibl/execute
"""


def job(host):
    payload = json.dumps({"project_id": "앱모드", "edition": 2,
                          "code": '[limbs:router]{op:"record",gateway:"GATEWAY"}'})
    return {"Label": LABEL, "StartInterval": INTERVAL, "RunAtLoad": True,
            "ProgramArguments": ["/bin/sh", "-c", SCRIPT, LABEL, host, *payload.split("GATEWAY")]}


def unload():
    service = DOMAIN + "/" + LABEL
    if not subprocess.run(["launchctl", "print", service], capture_output=True).returncode:
        subprocess.run(["launchctl", "bootout", service], check=True)


def configure(expected):
    directory = folder()
    target = directory / (LABEL + ".plist")
    config = directory / "monitor.json"
    if (AGENT.exists() or AGENT.is_symlink()) and not (AGENT.is_symlink() and AGENT.resolve() == target):
        raise RouterError("같은 이름의 다른 예약 작업이 있어 중단했습니다.")
    if expected is None:
        unload()
        AGENT.unlink(missing_ok=True)
        config.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        return
    if not mac(expected):
        raise RouterError("신뢰하는 공유기의 LAN MAC 주소를 지정하세요.")
    address = profile()["address"]
    host = urlsplit(address).hostname
    pin = dict(address=address, mac=mac(expected), model=model(address), enabled_at=time.time())
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if config.exists() and json.loads(config.read_text())["mac"] != pin["mac"]:
        raise RouterError("등록된 공유기가 다릅니다. 기존 기록을 분리한 뒤 다시 등록하세요.")
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    unload()
    config.write_text(json.dumps(pin))
    target.write_bytes(plistlib.dumps(job(host)))
    if not AGENT.is_symlink():
        AGENT.symlink_to(target)
    subprocess.run(["launchctl", "bootstrap", DOMAIN, str(AGENT)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--enable", metavar="LAN_MAC")
    group.add_argument("--disable", action="store_true")
    os.umask(0o077)
    try:
        configure(parser.parse_args().enable)
    except (OSError, RouterError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
