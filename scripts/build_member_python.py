#!/usr/bin/env python3
"""회원 Python 이미지 준비. 실행 권한이 있는 본체 관리자가 정본 루트에서 실행한다."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
import boot_paths  # noqa: E402,F401
import member_sandbox as sandbox  # noqa: E402


def recipe():
    return {name: (HERE / "member_python" / name).read_bytes().replace(b"\r\n", b"\n")
            for name in ("Dockerfile", "requirements.lock")}


def fingerprint(files):
    return hashlib.sha256(b"\0".join(files.values())).hexdigest()


def build():
    files = recipe()
    digest = fingerprint(files)
    if digest != sandbox.IMAGE_RECIPE:
        raise ValueError(f"검토된 회원 이미지 빌드와 다릅니다. 실제 지문 {digest}")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        context = base / "build"
        context.mkdir()
        for name, data in files.items():
            (context / name).write_bytes(data)
        cmd, env = sandbox._docker(str(base / "empty"))
        tag = "indiebiz-member-python:" + digest
        # 빌드 문맥에는 두 파일만 넣는다. 실행 시에는 태그 대신 이 빌드의 불변 ID를 쓴다.
        subprocess.run(cmd + ["build", "--iidfile", str(base / "id"), "-t", tag, str(context)],
                       env=env, check=True)
        image = (base / "id").read_text().strip()
        sandbox.validate_image(image)
        subprocess.run(cmd + ["run", "--rm", "--pull=never", "--network=none", "--read-only",
                              "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
                              "--tmpfs=/tmp:size=32m,mode=1777", "-e", "HOME=/tmp",
                              "-e", "OPENBLAS_NUM_THREADS=1", image, "python", "-IB", "-c",
                              "import pandas, numpy, matplotlib, openpyxl, xlrd, xlsxwriter, defusedxml, "
                              "pypdf, pdfplumber, reportlab, pillow_heif, markdown, bs4, nh3; "
                              "from PIL import ImageFont; ImageFont.truetype('/opt/NanumGothic.ttf', 12)"],
                       env=env, check=True, timeout=60)
    pin = sandbox.image_pin()
    pin.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=pin.parent, delete=False) as stream:
        stream.write(json.dumps({"image": image, "recipe": digest}).encode())
    os.replace(stream.name, pin)
    print(f"회원 Python 검증·설치 완료 {sandbox.image_id()}")


if __name__ == "__main__":
    build()
