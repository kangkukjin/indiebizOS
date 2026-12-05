"""Distribution staging must not share writable inodes with the live body."""
import importlib.util
import os
from pathlib import Path

import pytest



def stage_builder(repo, monkeypatch):
    script = Path(__file__).resolve().parents[1] / 'scripts/build_dist_stage.py'
    spec = importlib.util.spec_from_file_location('dist_stage_under_test', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name, value in {
        'REPO_ROOT': repo, 'DATA_DIR': repo / 'data',
        'STAGE_ROOT': repo / 'frontend/.dist_stage',
        'STAGE_DATA': repo / 'frontend/.dist_stage/data',
    }.items():
        monkeypatch.setattr(module, name, value)
    return module


@pytest.mark.parametrize('legacy_link', [False, True])
def test_staging_preserves_independent_bytes_and_permissions(tmp_path, monkeypatch, legacy_link):
    source = tmp_path / 'data/guides/example.md'
    source.parent.mkdir(parents=True)
    source.write_text('ORIGINAL', encoding='utf-8')
    source.chmod(0o640)
    builder = stage_builder(tmp_path, monkeypatch)
    monkeypatch.setattr(builder, 'tracked_data_files', lambda: ['guides/example.md'])
    target = builder.STAGE_DATA / 'guides/example.md'
    if legacy_link:
        target.parent.mkdir(parents=True)
        os.link(source, target)
    assert builder.build_stage() == 0
    assert source.read_bytes() == target.read_bytes() == b'ORIGINAL'
    assert target.stat().st_mode & 0o777 == 0o640
    assert not source.samefile(target)
    assert source.stat().st_nlink == target.stat().st_nlink == 1
    # In-place writes expose aliases that atomic editors can accidentally hide.
    source.write_text('LIVE EDIT', encoding='utf-8')
    assert target.read_text() == 'ORIGINAL'
    target.write_text('PACKAGING EDIT', encoding='utf-8')
    target.chmod(0o600)
    assert source.read_text() == 'LIVE EDIT'
    assert source.stat().st_mode & 0o777 == 0o640
    assert builder.build_stage() == 0
    assert target.read_text() == 'LIVE EDIT'
    assert not source.samefile(target)


def test_document_write_never_changes_a_packaged_copy_sharing_its_inode(tmp_path, monkeypatch):
    """옛 스테이지가 하드 링크로 남아 있어도 파일 도구의 쓰기는 새 파일로 갈아 끼운다 — 패키징 사본은 그대로다."""
    from test_essentials_support import load_handler, make_repo
    from tool_context import ToolContext
    repo = make_repo(tmp_path / 'repo')
    (repo / 'frontend').mkdir()
    relative = 'data/guides/report.md'
    source = repo / relative
    source.parent.mkdir(parents=True)
    source.write_text('OLD GUIDE')
    builder = stage_builder(repo, monkeypatch)
    target = builder.STAGE_ROOT / relative
    target.parent.mkdir(parents=True)
    os.link(source, target)
    handler = load_handler()
    monkeypatch.setattr(handler, '_REPO_ROOT', repo)
    for name in ('get_base_path', 'get_source_root', 'get_code_root'):
        monkeypatch.setattr('runtime_utils.' + name, lambda: repo)

    def call(tool, **args):
        return str(handler.execute(args, ToolContext(str(repo), tool, agent_id='owner')))

    made = call('write_file', path=str(source), content='NEW GUIDE')
    assert 'Error' not in made[:40], made
    assert source.read_text() == 'NEW GUIDE' and target.read_text() == 'OLD GUIDE'
    os.unlink(target)
    os.link(source, target)
    edited = call('edit_file', path=str(source), old_string='NEW', new_string='FINAL')
    assert 'Error' not in edited[:40], edited
    assert source.read_text() == 'FINAL GUIDE' and target.read_text() == 'NEW GUIDE'
