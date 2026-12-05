"""pip가 푼 전이 의존성에서 기본 공용 배포판을 제외한 바퀴만 부품에 설치한다."""
import json
import subprocess
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from packaging.utils import parse_wheel_filename
from part_requirements import entries, shared_files


def _pip(args, directory):
    result = subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-input", *args],
                            cwd=directory, capture_output=True, text=True, timeout=600)
    if result.returncode:
        raise ValueError("부품 의존성 설치 실패: " + (result.stderr or result.stdout)[-1600:])


def install_libraries(directory, requirements):
    options = []
    manifest = directory / "manifest.json"
    if manifest.is_file() and json.loads(manifest.read_bytes()).get("format") == "iblpack":
        if any(req.url for _, req, _ in entries(requirements)):
            raise ValueError("공유 묶음은 인덱스의 배포 라이브러리를 지정해야 합니다")
        options = ["--only-binary=:all:"]
    common = {}
    constraints = []
    for path in shared_files(Path(__file__).resolve().parents[1]):
        for name, req, _ in entries(path):
            if req.marker and not req.marker.evaluate():
                continue
            try:
                common[name] = version(name)
            except PackageNotFoundError:
                common[name] = None
            constraints.append(f"{name}{req.specifier}")
            if common[name]:
                constraints.append(f"{name}=={common[name]}")
    with tempfile.TemporaryDirectory(prefix="edition-wheels-") as work:
        wheels = Path(work)
        pins = wheels / "constraints.txt"
        pins.write_text("\n".join(constraints) + "\n", encoding="utf-8")
        _pip(["wheel", *options, "-c", str(pins), "-r", str(requirements), "-w", work], directory)
        private = []
        for wheel in sorted(wheels.glob("*.whl")):
            name = parse_wheel_filename(wheel.name)[0]
            if name not in common:
                private.append(str(wheel))
            elif common[name] is None:
                raise ValueError(f"기본 공용 의존성을 먼저 설치하세요: {name}")
        if private:
            _pip(["install", "--no-index", "--no-deps", "--target", str(directory / ".libraries"), *private],
                 directory)
