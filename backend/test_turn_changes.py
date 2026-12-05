"""턴 변경 기록·되돌리기(turn_changes) — 가짜 저장소에서 돈다. 정본을 건드리지 않는다.

설계: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.3·§4.4·§7.
"""
import hashlib
import os
import subprocess
from pathlib import Path

import pytest

import turn_changes as tc


def git(repo, *args):
    done = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def digest(folder):
    value = hashlib.sha256()
    for path in sorted(Path(folder).rglob('*')):
        if path.is_file():
            value.update(path.as_posix().encode())
            value.update(path.read_bytes())
    return value.hexdigest()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'body'
    (root / 'data/scripts').mkdir(parents=True)
    (root / 'backend').mkdir()
    (root / 'projects/work').mkdir(parents=True)
    git(root.parent, 'init', '-q', str(root))
    git(root, 'config', 'user.email', 't@t')
    git(root, 'config', 'user.name', 't')
    (root / '.gitignore').write_text('projects/\ndata/system_ai_state/\n')
    (root / 'data/scripts/registry.yaml').write_text('scripts:\n  a: {file: a.py}\n')
    (root / 'data/scripts/a.py').write_text('print("a v1")\n')
    (root / 'backend/m.py').write_text('X = 1\n')
    (root / 'backend/n.py').write_text('Y = 1\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'base')
    return root


def sealed(relative):
    return relative.startswith('backend/')


def write(repo, turn, relative, text):
    with tc.writing(repo, turn, relative):
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def test_권한_비트만_다른_원장을_고치고_충돌_없이_되돌린다(repo):
    """에피소드 7131: 색인은 100644, 작업 트리는 0600 인 원장. 내용만 비교한다."""
    os.chmod(repo / 'data/scripts/registry.yaml', 0o600)
    before = digest(repo / '.git')
    tc.open_turn(repo, 't1', agent='집사', user_origin=True)
    write(repo, 't1', 'data/scripts/registry.yaml', 'scripts:\n  a: {file: a.py, 납품: [x, y]}\n')
    write(repo, 't1', 'data/scripts/a.py', 'print("a v2")\n')
    assert sorted(tc.delta(repo, 't1')['exact']) == ['data/scripts/a.py', 'data/scripts/registry.yaml']
    result = tc.undo(repo, 't1')
    assert result == {'restored': ['data/scripts/a.py', 'data/scripts/registry.yaml'], 'skipped': {}}
    assert (repo / 'data/scripts/registry.yaml').read_text() == 'scripts:\n  a: {file: a.py}\n'
    assert (repo / 'data/scripts/registry.yaml').stat().st_mode & 0o777 == 0o600
    assert digest(repo / '.git') == before
    assert git(repo, 'status', '--porcelain') == ''


def test_쓰기_사이에_남이_고친_경로는_건드리지_않는다(repo):
    tc.open_turn(repo, 't2')
    write(repo, 't2', 'backend/m.py', 'X = 2\n')
    (repo / 'backend/m.py').write_text('X = 2\nUSER = 1\n')
    write(repo, 't2', 'backend/m.py', 'X = 3\nUSER = 1\n')
    write(repo, 't2', 'backend/n.py', 'Y = 2\n')
    result = tc.undo(repo, 't2')
    assert result['restored'] == ['backend/n.py'] and list(result['skipped']) == ['backend/m.py']
    assert (repo / 'backend/m.py').read_text() == 'X = 3\nUSER = 1\n'


def test_마지막_쓰기_뒤의_남의_변경을_보존한다(repo):
    tc.open_turn(repo, 't3')
    write(repo, 't3', 'backend/m.py', 'X = 3\n')
    (repo / 'backend/m.py').write_text('X = 3\n# later\n')
    result = tc.undo(repo, 't3')
    assert not result['restored'] and list(result['skipped']) == ['backend/m.py']
    assert (repo / 'backend/m.py').read_text() == 'X = 3\n# later\n'


def test_만든_파일은_지우고_지운_파일은_살리고_턴_전의_미커밋_변경으로_돌아간다(repo):
    (repo / 'backend/n.py').write_text('Y = 1\n# 사용자의 미커밋 변경\n')
    tc.open_turn(repo, 't4')
    write(repo, 't4', 'backend/new.py', 'Z = 1\n')
    with tc.writing(repo, 't4', 'backend/m.py'):
        (repo / 'backend/m.py').unlink()
    write(repo, 't4', 'backend/n.py', 'Y = 9\n')
    result = tc.undo(repo, 't4')
    assert result['restored'] == ['backend/m.py', 'backend/n.py', 'backend/new.py'] and not result['skipped']
    assert not (repo / 'backend/new.py').exists()
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
    assert (repo / 'backend/n.py').read_text() == 'Y = 1\n# 사용자의 미커밋 변경\n'


def test_몸이_모르는_변경은_other로_보이고_고를_때만_되돌린다(repo):
    tc.open_turn(repo, 't5')
    write(repo, 't5', 'backend/m.py', 'X = 5\n')
    (repo / 'backend/n.py').write_text('Y = 5\n')            # 셸이 썼을 수도, 남이 썼을 수도
    found = tc.delta(repo, 't5')
    assert list(found['exact']) == ['backend/m.py'] and list(found['other']) == ['backend/n.py']
    assert tc.undo(repo, 't5')['restored'] == ['backend/m.py']
    assert (repo / 'backend/n.py').read_text() == 'Y = 5\n'   # 자동으로는 건드리지 않는다
    assert tc.undo(repo, 't5', select=lambda rel: False, other=['backend/n.py'])['restored'] == ['backend/n.py']
    assert (repo / 'backend/n.py').read_text() == 'Y = 1\n'


def test_턴을_닫으면_확정하지_않은_봉인_나무_변경만_되돌린다(repo):
    tc.open_turn(repo, 't6', user_origin=True)
    write(repo, 't6', 'backend/m.py', 'X = 6\n')
    write(repo, 't6', 'backend/n.py', 'Y = 6\n')
    write(repo, 't6', 'data/scripts/a.py', 'print("a v6")\n')
    tc.mark_applied(repo, 't6', ['backend/m.py'])
    assert tc.holding(repo, sealed) == [{'turn': 't6', 'pid': os.getpid(), 'paths': ['backend/n.py']}]
    result = tc.close_turn(repo, 't6', sealed=sealed)
    assert result['restored'] == ['backend/n.py']
    assert (repo / 'backend/m.py').read_text() == 'X = 6\n'            # 확정한 것은 남는다
    assert (repo / 'backend/n.py').read_text() == 'Y = 1\n'            # 확정하지 않은 봉인 나무는 돌아간다
    assert (repo / 'data/scripts/a.py').read_text() == 'print("a v6")\n'   # 봉인되지 않는 나무는 그대로
    assert tc.holding(repo, sealed) == []
    assert tc.kept(repo) and tc.kept(repo)[0]['paths'] == ['backend/n.py']


def test_확정_뒤에_다시_고친_경로는_다시_미확정이다(repo):
    tc.open_turn(repo, 't7')
    write(repo, 't7', 'backend/m.py', 'X = 7\n')
    tc.mark_applied(repo, 't7', ['backend/m.py'])
    assert tc.unapplied(tc.read(repo, 't7'), sealed) == []
    write(repo, 't7', 'backend/m.py', 'X = 8\n')
    assert tc.unapplied(tc.read(repo, 't7'), sealed) == ['backend/m.py']


def test_되돌려_둔_시도본을_다음_턴이_다시_꺼낸다(repo):
    tc.open_turn(repo, 't8')
    write(repo, 't8', 'backend/m.py', 'X = 8\n')
    tc.close_turn(repo, 't8', sealed=sealed)
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
    tc.open_turn(repo, 't9')
    assert tc.reapply(repo, 't8', 't9')['restored'] == ['backend/m.py']
    assert (repo / 'backend/m.py').read_text() == 'X = 8\n'
    assert tc.unapplied(tc.read(repo, 't9'), sealed) == ['backend/m.py']
    assert tc.kept(repo) == []


def test_주인이_죽은_턴의_변경은_청소가_되돌린다(repo):
    tc.open_turn(repo, 't10')
    write(repo, 't10', 'backend/m.py', 'X = 10\n')
    assert tc.sweep_dead(repo, sealed, alive=lambda pid: True) == []
    swept = tc.sweep_dead(repo, sealed, alive=lambda pid: False)
    assert swept[0]['turn'] == 't10' and swept[0]['restored'] == ['backend/m.py']
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
    assert tc.read(repo, 't10')['closed']['outcome'] == 'worker_died'


def test_교체가_실패한_턴의_확정_변경을_되돌린다(repo):
    tc.open_turn(repo, 't11')
    write(repo, 't11', 'backend/m.py', 'X = 11\n')
    tc.mark_applied(repo, 't11', ['backend/m.py'],
                    swap={'paths': {'backend/m.py': tc.content_sha256(repo, 'backend/m.py')}})
    tc.close_turn(repo, 't11', sealed=sealed)
    assert [r['turn'] for r in tc.awaiting_swap(repo)] == ['t11']
    assert tc.undo_applied(repo, 't11')['restored'] == ['backend/m.py']
    tc.settle_swap(repo, 't11', 'rolled_back')
    assert tc.awaiting_swap(repo) == [] and (repo / 'backend/m.py').read_text() == 'X = 1\n'


def test_git이_무시하는_경로와_저장소_밖은_기록하지_않는다(repo, tmp_path):
    tc.open_turn(repo, 't12')
    write(repo, 't12', 'projects/work/out.txt', 'x')
    outside = tmp_path / 'elsewhere.txt'
    with tc.writing(repo, 't12', str(outside)):
        outside.write_text('y')
    assert tc.read(repo, 't12')['exact'] == {}


def test_열리지_않은_턴과_저장소가_아닌_곳은_조용히_지나간다(repo, tmp_path):
    write(repo, '없는턴', 'backend/m.py', 'X = 99\n')
    assert tc.read(repo, '없는턴') is None and (repo / 'backend/m.py').read_text() == 'X = 99\n'
    plain = tmp_path / 'plain'
    plain.mkdir()
    assert tc.open_turn(plain, 't') is None
    assert tc.undo(plain, 't') == {'restored': [], 'skipped': {}}


def test_오래된_닫힌_기록을_지운다(repo):
    tc.open_turn(repo, 't13')
    write(repo, 't13', 'backend/m.py', 'X = 13\n')
    tc.close_turn(repo, 't13')
    assert tc.prune(repo, now=tc.read(repo, 't13')['closed']['at'] + 31 * 86400) == 1
    assert tc.read(repo, 't13') is None


def test_셸이_만든_경로를_골라_턴의_변경으로_들인다(repo):
    tc.open_turn(repo, 't14')
    (repo / 'backend/gen.py').write_text('G = 1\n')              # 빌더·셸이 만든 파일
    (repo / 'backend/n.py').write_text('Y = 14\n')
    assert tc.adopt(repo, 't14', ['backend/gen.py', 'backend/m.py']) == ['backend/gen.py']   # 안 바뀐 것은 들이지 않는다
    assert list(tc.delta(repo, 't14')['other']) == ['backend/n.py']
    assert tc.undo(repo, 't14')['restored'] == ['backend/gen.py']
    assert not (repo / 'backend/gen.py').exists() and (repo / 'backend/n.py').read_text() == 'Y = 14\n'


def test_턴_전부터_미커밋이던_경로를_가려낸다(repo):
    (repo / 'backend/n.py').write_text('Y = 1\n# 미커밋\n')
    (repo / 'backend/untracked.py').write_text('U = 1\n')
    tc.open_turn(repo, 't15')
    write(repo, 't15', 'backend/m.py', 'X = 15\n')
    write(repo, 't15', 'backend/n.py', 'Y = 15\n')
    write(repo, 't15', 'backend/untracked.py', 'U = 15\n')
    write(repo, 't15', 'backend/fresh.py', 'F = 15\n')
    assert tc.clean_at_open(repo, 't15', 'backend/m.py') and tc.clean_at_open(repo, 't15', 'backend/fresh.py')
    assert not tc.clean_at_open(repo, 't15', 'backend/n.py')
    assert not tc.clean_at_open(repo, 't15', 'backend/untracked.py')


def test_남길_것이_없는_턴_기록은_닫을_때_사라진다(repo):
    tc.open_turn(repo, 't16')
    assert (repo / tc.HOME / 'turns/t16.json').exists()
    tc.close_turn(repo, 't16', sealed=sealed)
    assert tc.read(repo, 't16') is None and not list((repo / tc.HOME).glob('*/t16.json'))
    tc.open_turn(repo, 't17')
    write(repo, 't17', 'data/scripts/a.py', 'print("a v17")\n')
    tc.close_turn(repo, 't17', sealed=sealed)
    assert (repo / tc.HOME / 'closed/t17.json').exists() and not (repo / tc.HOME / 'turns/t17.json').exists()
    assert tc.undo(repo, 't17')['restored'] == ['data/scripts/a.py']       # 닫힌 뒤에도 key 로 되돌린다


def test_git이_보는_경로만_visible이다(repo, tmp_path):
    assert tc.visible(repo, 'backend/m.py') == 'backend/m.py'
    assert tc.visible(repo, str(repo / 'projects/work/x.txt')) is None
    assert tc.visible(repo, str(tmp_path / 'elsewhere.txt')) is None
