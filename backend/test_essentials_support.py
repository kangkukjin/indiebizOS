"""system_essentials 패키지를 시험에서 싣는 도우미 — 다른 시험 파일이 가져다 쓴다. 도우미 자체의 계약은 아래 시험 하나가 지킨다."""
import importlib.util
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "data/packages/installed/tools/system_essentials"

BOOT_PATHS_STUB = '''import os, sys
_H = os.path.dirname(os.path.abspath(__file__))
for d in ("base", "cognition"):
    p = os.path.join(_H, d)
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)
'''


def module(name):
    """패키지의 모듈 하나를 시험마다 새로 싣는다(모듈 전역을 시험끼리 나누지 않는다)."""
    spec = importlib.util.spec_from_file_location("essentials_test_" + name, PKG / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_handler():
    return module("handler")


def make_repo(tmp: Path, git=True) -> Path:
    """최소 가짜 저장소 — backend 층 구조 + boot_paths 스텁."""
    (tmp / "backend" / "cognition").mkdir(parents=True)
    (tmp / "backend" / "base").mkdir(parents=True)
    (tmp / "scripts").mkdir()
    (tmp / "data" / "system_ai_state").mkdir(parents=True)
    (tmp / "backend" / "boot_paths.py").write_text(BOOT_PATHS_STUB)
    (tmp / "backend" / "cognition" / "victim.py").write_text("VALUE = 'original'\n")
    (tmp / "backend" / "cognition" / "bystander.py").write_text("OTHER = 'live'\n")
    if git:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
            subprocess.run(["git"] + args, cwd=tmp, env=env, capture_output=True)
    return tmp


def test_helpers_give_each_test_its_own_module_and_a_committed_repo(tmp_path):
    first, second = module("fs_edit"), module("fs_edit")
    assert first is not second and callable(first.miss_diagnosis)       # 모듈 전역을 시험끼리 나누지 않는다
    repo = make_repo(tmp_path)
    done = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout == ""                    # 깨끗한 첫 커밋에서 시작한다
    assert (repo / "backend/cognition/victim.py").read_text() == "VALUE = 'original'\n"
