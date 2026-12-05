"""확정 때 빌더가 세는 문서 계수는 각인 뒤의 색인과 같고, 정본 색인을 건드리지 않는다(derived_outputs._candidate_index)."""
import subprocess
from pathlib import Path

import pytest
import boot_paths  # noqa: F401


@pytest.fixture
def candidate_repo(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.delenv("GIT_INDEX_FILE", raising=False)
    import iblbuild_docs
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    def write(relative):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# sample\n")
    git("init")
    for name in ("backend/base/old.py", "backend/cognition/kept.py", "data/guides/old.md"):
        write(name)
    (tmp_path / ".gitignore").write_text("scratch.py\nignored.md\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base")
    for name in ("backend/ibl/new.py", "backend/ibl/scratch.py", "backend/test_new.py",
                 "data/guides/new.md", "data/guides/second.md", "data/guides/ignored.md"):
        write(name)
    (tmp_path / "backend/base/old.py").unlink()
    (tmp_path / "data/guides/old.md").unlink()
    return tmp_path, iblbuild_docs, git


CHANGED = ["backend/ibl/new.py", "backend/test_new.py", "backend/base/old.py",
           "data/guides/new.md", "data/guides/second.md", "data/guides/old.md"]


def test_candidate_index_counts_match_the_eventual_commit_without_touching_the_real_index(candidate_repo, monkeypatch):
    import derived_outputs
    root, build, git = candidate_repo
    data = {"nodes": {"self": {"actions": {}}}}
    normal = build.collect_doc_facts(root, data)
    assert normal["layers"]["base"] == 1 and normal["layers"]["ibl"] == 0
    index = (root / ".git/index").read_bytes()
    with derived_outputs._candidate_index(root, CHANGED) as candidate_index:
        assert candidate_index and Path(candidate_index).is_file()
        monkeypatch.setenv("GIT_INDEX_FILE", candidate_index)
        candidate = build.collect_doc_facts(root, data)
        monkeypatch.delenv("GIT_INDEX_FILE")
    assert not Path(candidate_index).exists()                      # 임시 색인은 남지 않는다
    assert candidate["backend_py"] == 2
    assert candidate["layers"]["base"] == 0 and candidate["layers"]["ibl"] == 1
    assert candidate["guides_n"] == 2
    assert (root / ".git/index").read_bytes() == index             # 정본 색인은 그대로
    git("add", "-A")
    committed = build.collect_doc_facts(root, data)
    for field in ("backend_py", "layers", "guides_n"):
        assert committed[field] == candidate[field]


def test_candidate_index_without_paths_is_the_committed_tree(candidate_repo, monkeypatch):
    """얹을 경로가 없으면 커밋된 나무 그대로다 — 빈 경로 목록이 작업 폴더 전체를 얹지 않는다."""
    import derived_outputs
    root, build, _ = candidate_repo
    with derived_outputs._candidate_index(root, []) as candidate_index:
        assert candidate_index
        monkeypatch.setenv("GIT_INDEX_FILE", candidate_index)
        facts = build.collect_doc_facts(root, {"nodes": {"self": {"actions": {}}}})
        monkeypatch.delenv("GIT_INDEX_FILE")
    assert facts["backend_py"] == 2 and facts["layers"]["base"] == 1 and facts["layers"]["ibl"] == 0
    assert facts["guides_n"] == 1


def test_candidate_index_that_cannot_be_built_falls_back_to_the_real_index(candidate_repo):
    """git 이 무시하는 경로처럼 얹을 수 없는 것이 섞이면 None — 빌더는 정본 색인으로 돈다(멈추지 않는다)."""
    import derived_outputs
    root, _, _ = candidate_repo
    with derived_outputs._candidate_index(root, ["backend/ibl/scratch.py"]) as candidate_index:
        assert candidate_index is None


if __name__ == "__main__":
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
