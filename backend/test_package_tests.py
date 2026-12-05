"""기본 묶음이 자기 폴더에 가진 시험(tests/)을 기본 회귀에 넣는다.

묶음의 시험은 묶음과 함께 다닌다 — 선반으로 내리면 여기서도 함께 빠지고, 기본으로 올리면 다시 든다.
묶음 시험은 자기 임시 몸을 세우므로(세션 범위 환경 변수) 다른 시험과 섞이지 않게 별도 프로세스로 돌린다.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SUITES = sorted(p for p in ROOT.glob("data/packages/installed/*/*/tests") if any(p.glob("test_*.py")))


@pytest.mark.parametrize("suite", SUITES, ids=lambda p: p.parent.name)
def test_base_package_own_tests(suite):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("INDIEBIZ_", "PYTEST_"))}
    result = subprocess.run([sys.executable, "-m", "pytest", str(suite), "-p", "no:cacheprovider"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
