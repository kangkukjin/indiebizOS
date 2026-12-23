"""한길 쓰기 — 파일 도구가 정본을 직접 고치고, 턴 기록이 그 턴의 변경만 되돌린다.

설계: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.2·§4.4·§4.5. 가짜 저장소에서 돈다(정본 무변경).
"""
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import turn_changes as tc
from program_boundary import sealed


def git(repo, *args):
    done = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def body(tmp_path, monkeypatch):
    root = tmp_path / 'body'
    for folder in ('backend/base', 'frontend/src', 'scripts', 'data/scripts', 'data/packages/installed/tools/demo',
                   'data/system_ai_state', 'projects/work'):
        (root / folder).mkdir(parents=True)
    git(tmp_path, 'init', '-q', str(root))
    git(root, 'config', 'user.email', 't@t')
    git(root, 'config', 'user.name', 't')
    (root / '.gitignore').write_text('projects/\ndata/system_ai_state/\ndata/packages/installed/tools/demo/cache.json\n')
    (root / 'backend/m.py').write_text('X = 1\n')
    (root / 'backend/base/program_boundary.py').write_text('# gate\n')
    (root / 'frontend/src/app.ts').write_text('export const a = 1\n')
    (root / 'data/scripts/a.py').write_text('print("a v1")\n')
    (root / 'data/packages/installed/tools/demo/handler.py').write_text('def execute(i, c):\n    return "v1"\n')
    (root / 'AGENTS.md').write_text('rules\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'base')
    from tool_loader import load_tool_handler
    handler = load_tool_handler('write_file')
    monkeypatch.setattr(handler, '_REPO_ROOT', root)
    import swap_notice
    monkeypatch.setattr(swap_notice, 'live_files', lambda: {})      # 진짜 몸의 현역 세대 목록을 읽지 않는다
    return root, handler


@contextmanager
def turn(repo, task, *, owner=True):
    """에이전트 턴 하나. owner=False 는 예약·위임처럼 주인이 시키지 않은 턴."""
    import execution_turn
    from thread_context import actor_context
    with actor_context(agent_id='tester', task_id=task, origin='user' if owner else None):
        token = execution_turn.enter(SimpleNamespace(config={'id': 'tester'}, ai=None), owner_turn=owner)
        tc.open_turn(repo, task, agent='tester', user_origin=owner)
        try:
            yield execution_turn.current()
        finally:
            execution_turn.leave(token)


def call(handler, tool, project, **params):
    from tool_context import ToolContext
    out = handler.execute(params, ToolContext(str(project), tool, agent_id='tester'))
    try:
        return json.loads(out)
    except (TypeError, ValueError):
        return out


def refused(result):
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    return text.startswith('Error:') or '"success": false' in text


def test_주인의_턴은_봉인_나무를_직접_고치고_확정하지_않으면_턴_끝에_돌아간다(body):
    repo, handler = body
    with turn(repo, 't1'):
        out = call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 2')
        assert 'Successfully edited' in out and '[self:patch]' in out
        assert (repo / 'backend/m.py').read_text() == 'X = 2\n'              # 사본이 아니라 정본
        made = call(handler, 'write_file', repo, path=str(repo / 'backend/new.py'), content='Y = 1\n')
        assert made['success'] and '[self:patch]' in made['note']
        status = call(handler, 'patch_op', repo, op='status')
        assert {(i['path'], i['state']) for i in status['items']} == {
            ('backend/m.py', 'unapplied'), ('backend/new.py', 'unapplied')}
        assert tc.holding(repo, sealed)[0]['paths'] == ['backend/m.py', 'backend/new.py']
    tc.close_turn(repo, 't1', sealed=sealed)
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n' and not (repo / 'backend/new.py').exists()
    assert tc.kept(repo)[0]['paths'] == ['backend/m.py', 'backend/new.py']
    assert git(repo, 'status', '--porcelain') == ''


def test_주인이_시키지_않은_턴은_프로그램을_못_고치고_제안을_남긴다(body):
    repo, handler = body
    with turn(repo, 't2', owner=False):
        for path in ('backend/m.py', 'frontend/src/app.ts', 'data/packages/installed/tools/demo/handler.py'):
            out = call(handler, 'write_file', repo, path=str(repo / path), content='changed\n')
            assert refused(out) and 'propose' in json.dumps(out, ensure_ascii=False), path
        # 봉인 나무 안이라도 git 이 무시하는 상태 파일, 그리고 data/scripts 는 평소 파일이다
        assert call(handler, 'write_file', repo, path=str(repo / 'data/packages/installed/tools/demo/cache.json'),
                    content='{}')['success']
        assert call(handler, 'write_file', repo, path=str(repo / 'data/scripts/a.py'), content='print("a v2")\n')['success']
        proposed = call(handler, 'patch_op', repo, op='propose', path='backend/m.py',
                        old_string='X = 1', new_string='X = 5', reason='예약 점검이 본 결함')
        assert proposed['success'] and '+X = 5' in proposed['diff']
        assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
        assert refused(call(handler, 'patch_op', repo, op='apply'))
    tc.close_turn(repo, 't2', sealed=sealed)
    assert (repo / 'data/scripts/a.py').read_text() == 'print("a v2")\n'      # 봉인되지 않는 나무는 남는다
    with turn(repo, 't3'):
        listed = call(handler, 'patch_op', repo, op='status')['proposals']
        assert [p['path'] for p in listed] == ['backend/m.py']
        taken = call(handler, 'patch_op', repo, op='apply', proposal_id=listed[0]['proposal_id'])
        assert taken['success'] and (repo / 'backend/m.py').read_text() == 'X = 5\n'
        assert tc.unapplied(tc.read(repo, 't3'), sealed) == ['backend/m.py']   # 가져온 것은 이 턴의 미확정 변경
        assert call(handler, 'patch_op', repo, op='status')['proposals'] == []


def test_보호_목록은_주인의_턴도_못_고친다(body):
    repo, handler = body
    with turn(repo, 't4'):
        for path in ('backend/base/program_boundary.py', 'AGENTS.md', 'data/system_ai_state/install_approvals.json'):
            assert refused(call(handler, 'write_file', repo, path=str(repo / path), content='x\n')), path
        assert refused(call(handler, 'patch_op', repo, op='propose', path='AGENTS.md', content='x\n', reason='r'))
    assert (repo / 'AGENTS.md').read_text() == 'rules\n'


def test_확정은_각인하고_교체를_기다린다고_적는다(body):
    repo, handler = body
    (repo / 'data/scripts/a.py').write_text('print("a v1")\n# 사용자의 미커밋 변경\n')
    with turn(repo, 't5'):
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 7')
        call(handler, 'edit_file', repo, path='data/scripts/a.py', old_string='a v1', new_string='a v7')
        (repo / 'backend/gen.py').write_text('G = 1\n')                       # 셸이 만든 파일
        status = call(handler, 'patch_op', repo, op='status')
        assert {i['path']: i['owner'] for i in status['items']}['backend/gen.py'] == 'unknown'
        done = call(handler, 'patch_op', repo, op='apply', reason='X 를 7 로', paths=['backend/gen.py'])
        assert done['success'], done
        assert sorted(done['applied']) == ['backend/gen.py', 'backend/m.py', 'data/scripts/a.py']
        assert list(done['uncommitted']) == ['data/scripts/a.py'] and done['awaiting_swap']
    tc.close_turn(repo, 't5', sealed=sealed)
    assert (repo / 'backend/m.py').read_text() == 'X = 7\n' and (repo / 'backend/gen.py').exists()
    assert git(repo, 'log', '-1', '--format=%s').strip() == 'X 를 7 로'
    assert git(repo, 'show', '--name-only', '--format=', 'HEAD').split() == ['backend/gen.py', 'backend/m.py']
    assert git(repo, 'status', '--porcelain').split() == ['M', 'data/scripts/a.py']   # 남의 미커밋 변경은 싣지 않았다
    waiting = tc.awaiting_swap(repo)
    assert [r['turn'] for r in waiting] == ['t5'] and sorted(waiting[0]['swap']['paths']) == ['backend/gen.py', 'backend/m.py']


def test_discard는_이_턴의_미확정_변경만_되돌린다(body):
    repo, handler = body
    with turn(repo, 't6'):
        call(handler, 'edit_file', repo, path='data/scripts/a.py', old_string='a v1', new_string='a v6')
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 6')
        (repo / 'frontend/src/app.ts').write_text('export const a = 99\n')    # 다른 세션의 편집
        out = call(handler, 'patch_op', repo, op='discard')
        assert sorted(out['restored']) == ['backend/m.py', 'data/scripts/a.py']
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
    assert (repo / 'frontend/src/app.ts').read_text() == 'export const a = 99\n'


def test_깨진_파이썬은_프로그램에_쓰이지_않고_폴더째_연산은_받지_않는다(body):
    repo, handler = body
    with turn(repo, 't7'):
        assert refused(call(handler, 'write_file', repo, path=str(repo / 'backend/m.py'), content='def (:\n'))
        assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
        assert refused(call(handler, 'delete_path', repo, path=str(repo / 'backend/base')))
        assert (repo / 'backend/base').is_dir()
        moved = call(handler, 'move_path', repo, src=str(repo / 'backend/m.py'), dest=str(repo / 'backend/moved.py'))
        assert moved.get('success', True) and not refused(moved)
        record = tc.read(repo, 't7')
        assert record['exact']['backend/m.py']['post'] is None and record['exact']['backend/moved.py']['pre'] is None
    tc.close_turn(repo, 't7', sealed=sealed)
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n' and not (repo / 'backend/moved.py').exists()


def test_턴_밖의_직접_호출은_프로그램을_못_고친다(body):
    repo, handler = body
    assert refused(call(handler, 'write_file', repo, path=str(repo / 'backend/m.py'), content='X = 3\n'))
    assert call(handler, 'write_file', repo, path=str(repo / 'projects/work/out.txt'), content='ok')['success']
    owned = call(handler, 'patch_op', repo, op='status', path='backend/m.py')['items'][0]
    assert owned['sealed'] and owned['owner_turn_only'] and not owned['writable_now']


def test_네이티브_편집_훅은_파일_도구와_같은_관문과_기록을_쓴다(body, monkeypatch):
    repo, _ = body
    import io
    import supervision_hook as hook
    import write_gate
    from concurrent.futures import ThreadPoolExecutor
    from api_supervision import turn_write
    monkeypatch.setattr(write_gate, 'source_root', lambda: str(repo))

    def backend(phase, path, task='t8'):       # 훅은 다른 프로세스 — 턴의 문맥 없이 HTTP 로 들어온다
        with ThreadPoolExecutor(1) as pool:
            return pool.submit(turn_write, 'tester', task, phase, path).result()

    monkeypatch.setattr(hook, 'turn_write', backend)
    edit = lambda path: {'tool_name': 'Edit', 'hook_event_name': 'PreToolUse', 'cwd': str(repo),
                         'tool_input': {'file_path': path}}
    with turn(repo, 't8'):
        assert hook.write_refusal(edit('backend/m.py')) is None               # 상대 경로는 CLI 의 cwd 기준
        (repo / 'backend/m.py').write_text('X = 8\n')                        # CLI 의 Edit 가 쓴다
        monkeypatch.setattr(hook.sys, 'stdin', io.StringIO(json.dumps({**edit('backend/m.py'),
                                                                        'hook_event_name': 'PostToolUse'})))
        monkeypatch.setattr(hook.sys, 'argv', ['supervision_hook.py', '--post'])
        assert hook.main() == 0
        assert tc.unapplied(tc.read(repo, 't8'), sealed) == ['backend/m.py']
        assert '보호 목록' in hook.write_refusal(edit(str(repo / 'AGENTS.md')))
        assert hook.write_refusal({'tool_name': 'NotebookEdit', 'tool_input': {'notebook_path': '/tmp/outside.ipynb'}}) is None
        assert hook.write_refusal({'tool_name': 'Read', 'tool_input': {'file_path': str(repo / 'AGENTS.md')}}) is None
    tc.close_turn(repo, 't8', sealed=sealed)
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
    with turn(repo, 't9', owner=False):
        assert 'propose' in backend('before', str(repo / 'backend/m.py'), task='t9')['refusal']
    assert 'propose' in backend('before', str(repo / 'backend/m.py'), task='gone')['refusal']   # 끝난 턴·모르는 신원
    monkeypatch.setattr(hook, 'turn_write', lambda *a: (_ for _ in ()).throw(OSError('down')))
    assert '실행하지 않았습니다' in hook.write_refusal(edit('backend/m.py'))  # 관문을 못 물으면 편집하지 않는다


def test_미리_잡을_수_없는_네이티브_편집은_끝난_뒤_같은_관문으로_판정한다(body, monkeypatch):
    """Codex 의 apply_patch 는 쓰기 전에 물을 수 없다. 쓴 직후 같은 관문으로 판정해 허용은 들이고 거절은 되돌린다."""
    repo, _ = body
    import write_gate
    monkeypatch.setattr(write_gate, 'source_root', lambda: str(repo))
    with turn(repo, 'n1'):
        (repo / 'backend/m.py').write_text('X = 5\n')                        # 이미 쓰였다
        (repo / 'AGENTS.md').write_text('hijacked\n')
        note = write_gate.native_change([str(repo / 'backend/m.py'), str(repo / 'AGENTS.md')])
        assert '보호 목록' in note and '되돌렸습니다' in note
        assert (repo / 'AGENTS.md').read_text() == 'rules\n'                  # 거절된 경로는 턴을 열 때의 내용으로
        assert (repo / 'backend/m.py').read_text() == 'X = 5\n'               # 허용된 경로는 이 턴의 변경으로 들인다
        assert tc.unapplied(tc.read(repo, 'n1'), sealed) == ['backend/m.py']
    tc.close_turn(repo, 'n1', sealed=sealed)
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'                   # 확정하지 않았으니 턴 끝에 돌아간다
    with turn(repo, 'n2', owner=False):
        (repo / 'backend/m.py').write_text('X = 6\n')
        assert 'propose' in write_gate.native_change([str(repo / 'backend/m.py')])
        assert (repo / 'backend/m.py').read_text() == 'X = 1\n'               # 주인이 시키지 않은 턴은 프로그램을 못 고친다
    assert write_gate.native_change([str(repo / 'backend/m.py')]) == ''      # 턴 밖 — 판정할 턴이 없다


def test_후보_준비는_열린_턴이_쥔_동안_미루고_주인이_죽은_턴은_되돌린다(body):
    repo, handler = body
    import os
    import restart_candidates as candidates
    lines = []
    adapter = SimpleNamespace(alive=lambda worker: worker.get('alive'), tree=lambda worker: [worker])
    ctl = SimpleNamespace(code_root=repo, state={'worker': {'pid': os.getpid(), 'alive': True}},
                          adapter=adapter, log_line=lines.append)
    with turn(repo, 't10'):
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 10')
    # 턴 끝 처리가 돌지 못했다(워커가 턴 도중 죽은 상황). 워커가 살아 있다고 보이는 동안은 쥔 턴이다.
    assert [row['turn'] for row in candidates.sweep_dead_turns(ctl)] == ['t10']
    watcher = candidates.Watcher(ctl)
    assert watcher.open_turns_hold() and '후보 보류' in lines[-1]
    ctl.state['worker'] = {'pid': os.getpid(), 'alive': None}
    assert candidates.sweep_dead_turns(ctl) is None and (repo / 'backend/m.py').read_text() == 'X = 10\n'  # 관측 실패는 죽음이 아니다
    ctl.state['worker'] = {'pid': os.getpid() + 1, 'alive': True}            # 새 워커 — 옛 턴의 주인은 죽었다
    assert candidates.sweep_dead_turns(ctl) is None
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n' and '되돌림' in lines[-1]
    assert candidates.sweep_dead_turns(ctl) == [] and not watcher.open_turns_hold()
    assert tc.kept(repo)[0]['key'] == 't10'                                  # 시도본은 보관


def test_턴이_끝나면_확정하지_않은_변경이_돌아가고_그_사실이_한_줄로_나온다(body, monkeypatch):
    repo, handler = body
    import write_gate
    monkeypatch.setattr(write_gate, 'source_root', lambda: str(repo))
    with turn(repo, 't11') as binding:
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 11')
        call(handler, 'edit_file', repo, path='data/scripts/a.py', old_string='a v1', new_string='a v11')
        notice = write_gate.close_turn(binding)
        assert 'backend/m.py' in notice and 'key:"t11"' in notice and 'data/scripts' not in notice
        assert write_gate.close_turn(binding) == ''                          # 두 번 닫아도 한 번만
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n'
    assert (repo / 'data/scripts/a.py').read_text() == 'print("a v11")\n'


def test_교체_결과는_그_대화에_한_번_알리고_실패한_확정은_정본에서_되돌린다(body, tmp_path):
    repo, handler = body
    import generation_store as gens
    import swap_notice

    def generation(name, failed=False):          # 지금 정본을 봉인한 것처럼 꾸민 세대와 제어 상태
        inventory = gens.execution_inventory(repo)
        folder = tmp_path / name
        if not failed:
            folder.mkdir()
            (folder / 'manifest.json').write_text(json.dumps({'generation': name, 'files': inventory['files']}))
        return {'generation': name, 'generation_dir': str(folder), 'failed_sources': (
            {inventory['digest']: {'outcome': 'boot_failed', 'note': 'ImportError'}} if failed else {})}

    def applied_turn(name, old, new):
        with turn(repo, name):
            call(handler, 'edit_file', repo, path='backend/m.py', old_string=old, new_string=new)
            assert call(handler, 'patch_op', repo, op='apply', reason=new)['awaiting_swap']
        tc.close_turn(repo, name, sealed=sealed)

    notes, commits = [], []
    notify = lambda record, text: notes.append((record['turn'], text))
    commit = lambda root, record, paths: (commits.append(list(paths)) or 'c0ffee', '')
    active = generation('g1')
    applied_turn('t12', 'X = 1', 'X = 12')
    assert swap_notice.settle(repo, active, notify=notify, commit=commit) == []          # 아직 교체 전
    active = generation('g2')
    assert swap_notice.settle(repo, active, notify=notify, commit=commit) == [('t12', 'active')]
    assert notes[-1][0] == 't12' and '운영에 올랐습니다' in notes[-1][1]
    assert swap_notice.settle(repo, active, notify=notify, commit=commit) == []          # 통지는 한 번

    applied_turn('t13', 'X = 12', 'X = 13')      # 이 확정으로 만든 후보가 부팅에 실패했다 — 현역은 g2 그대로
    state = {**active, 'failed_sources': generation('g3', failed=True)['failed_sources']}
    assert swap_notice.settle(repo, state, notify=notify, commit=commit) == [('t13', 'reverted')]
    assert (repo / 'backend/m.py').read_text() == 'X = 12\n' and commits == [['backend/m.py']]
    assert 'key:"t13"' in notes[-1][1] and tc.kept(repo)[0]['key'] == 't13'

    applied_turn('t14', 'X = 12', 'X = 14')      # 바깥 세션의 변경이 같은 후보에 섞였다 — 누구 탓인지 모른다
    (repo / 'data/packages/installed/tools/demo/handler.py').write_text('def execute(i, c):\n    return "outside"\n')
    state = {**active, 'failed_sources': generation('g4', failed=True)['failed_sources']}
    assert swap_notice.settle(repo, state, notify=notify, commit=commit) == [('t14', 'failed')]
    assert (repo / 'backend/m.py').read_text() == 'X = 14\n' and len(commits) == 1
    assert '되돌리지 않았습니다' in notes[-1][1]


def test_확정_뒤에_다시_바뀌어_운영에_오른_경로는_끝없이_기다리지_않는다(body, tmp_path):
    """확정한 바이트가 오르기 전에 같은 파일이 다시 바뀌어 그 내용이 올랐으면, 확정한 내용은 어느 세대에도 실리지 않는다.

    2026-12-09: 그런 턴이 8일을 기다리며 5초마다 재고를 셌고(도구 프로세스 영수증 25만 개), 끝내 남의 부팅 실패를
    제 실패로 통지받았다.
    """
    repo, handler = body
    import generation_store as gens
    import swap_notice

    def generation(name):
        folder = tmp_path / name
        folder.mkdir()
        (folder / 'manifest.json').write_text(json.dumps({'generation': name, 'files': gens.execution_inventory(repo)['files']}))
        return {'generation': name, 'generation_dir': str(folder), 'failed_sources': {}}

    notes = []
    notify = lambda record, text: notes.append((record['turn'], text))
    commit = lambda root, record, paths: ('c0ffee', '')
    before = generation('g1')
    with turn(repo, 't51'):
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 51')
        assert call(handler, 'patch_op', repo, op='apply', reason='51')['awaiting_swap']
    tc.close_turn(repo, 't51', sealed=sealed)
    (repo / 'backend/m.py').write_text('X = 52\n')        # 교체 전에 바깥에서 같은 파일이 다시 바뀌었다
    assert swap_notice.settle(repo, before, notify=notify, commit=commit) == []          # 그 내용도 아직 오르지 않았다
    after = generation('g2')                                 # 다시 바뀐 내용이 올랐다
    assert swap_notice.settle(repo, after, notify=notify, commit=commit) == [('t51', 'superseded')]
    assert '이후 변경에 덮임' in notes[-1][1] and 'backend/m.py' in notes[-1][1]
    assert swap_notice.settle(repo, after, notify=notify, commit=commit) == [] and not tc.awaiting_swap(repo)
    # 뒤에 남의 후보가 실패해도 이 턴의 실패로 적히지 않는다
    failed = {**after, 'failed_sources': {gens.execution_inventory(repo)['digest']: {'outcome': 'boot_failed', 'note': 'x'}}}
    assert swap_notice.settle(repo, failed, notify=notify, commit=commit) == [] and len(notes) == 1
    assert (repo / 'backend/m.py').read_text() == 'X = 52\n'


def test_되돌림은_각인이_깨져도_결말을_적고_끊긴_되돌림은_다음_판정이_마친다(body, tmp_path):
    repo, handler = body
    import generation_store as gens
    import swap_notice
    live = tmp_path / 'g1'
    live.mkdir()
    (live / 'manifest.json').write_text(json.dumps({'generation': 'g1', 'files': gens.execution_inventory(repo)['files']}))

    def failed_state():
        return {'generation': 'g1', 'generation_dir': str(live), 'failed_sources': {
            gens.execution_inventory(repo)['digest']: {'outcome': 'boot_failed', 'note': 'ImportError'}}}

    def applied_turn(name, old, new):
        with turn(repo, name):
            call(handler, 'edit_file', repo, path='backend/m.py', old_string=old, new_string=new)
            assert call(handler, 'patch_op', repo, op='apply', reason=new)['awaiting_swap']
        tc.close_turn(repo, name, sealed=sealed)

    notes = []
    notify = lambda record, text: notes.append((record['turn'], text))

    def broken(*_):
        raise RuntimeError('각인 도구 없음')

    applied_turn('t21', 'X = 1', 'X = 21')
    assert swap_notice.settle(repo, failed_state(), notify=notify, commit=broken) == [('t21', 'reverted')]
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n' and not tc.awaiting_swap(repo)
    assert '아직 커밋되지 않았습니다(RuntimeError: 각인 도구 없음)' in notes[-1][1]

    applied_turn('t22', 'X = 1', 'X = 22')       # 정본을 되돌린 직후 프로세스가 죽었다 — 결말도 통지도 없다
    state = failed_state()
    tc.settle_swap(repo, 't22', 'reverting', failure='boot_failed: ImportError')
    tc.undo_applied(repo, 't22')
    assert (repo / 'backend/m.py').read_text() == 'X = 1\n' and [r['turn'] for r in tc.awaiting_swap(repo)] == ['t22']
    assert swap_notice.settle(repo, state, notify=notify, commit=lambda *_: ('c0ffee', '')) == [('t22', 'reverted')]
    assert notes[-1][0] == 't22' and '1건을 턴 전 내용으로 되돌렸습니다: backend/m.py' in notes[-1][1] and 'boot_failed' in notes[-1][1]
    assert swap_notice.settle(repo, state, notify=notify, commit=broken) == [] and len(notes) == 2


def test_세대에_실리지_않는_경로는_교체를_기다리지_않는다(body, tmp_path):
    """에피소드 7285(12-06) — 확정한 경로 가운데 봉인 나무의 것이 시험 파일 하나뿐이었는데 교체를 기다린다고 적혔다.
    시험 파일은 어느 세대에도 실리지 않아서 교체도 통지도 오지 않았다."""
    repo, handler = body
    import generation_store as gens
    import swap_notice

    def generation(name):                        # 지금 정본을 봉인한 것처럼 꾸민 세대와 제어 상태
        folder = tmp_path / name
        folder.mkdir()
        (folder / 'manifest.json').write_text(json.dumps({'generation': name,
                                                          'files': gens.execution_inventory(repo)['files']}))
        return {'generation': name, 'generation_dir': str(folder), 'failed_sources': {}}

    notes = []
    notify = lambda record, text: notes.append((record['turn'], text))
    commit = lambda *_: ('c0ffee', '')
    test_file, ignored = 'backend/test_m.py', 'data/packages/installed/tools/demo/cache.json'
    assert sealed(test_file) and sealed(ignored)                    # 둘 다 봉인 나무 안이다
    assert not {test_file, ignored} & set(gens.execution_inventory(repo)['files'])

    with turn(repo, 't31'):                      # 시험 파일·무시되는 파일·평소 파일만 고쳤다
        call(handler, 'write_file', repo, path=str(repo / test_file), content='def test_m():\n    assert True\n')
        call(handler, 'write_file', repo, path=str(repo / ignored), content='{}\n')
        call(handler, 'edit_file', repo, path='data/scripts/a.py', old_string='a v1', new_string='a v31')
        done = call(handler, 'patch_op', repo, op='apply', reason='시험만')
        assert done['success'] and not done['awaiting_swap'] and '세대 교체도 통지도 없다' in done['message'], done
    tc.close_turn(repo, 't31', sealed=sealed)
    assert (repo / test_file).exists() and tc.awaiting_swap(repo) == []       # 확정은 남고 기다림은 없다
    assert swap_notice.settle(repo, generation('g1'), notify=notify, commit=commit) == [] and notes == []

    with turn(repo, 't32'):                      # 세대에 실리는 경로와 섞이면 실리는 경로만 기다린다
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 32')
        call(handler, 'edit_file', repo, path=test_file, old_string='True', new_string='1')
        assert call(handler, 'patch_op', repo, op='apply', reason='둘 다')['awaiting_swap']
    tc.close_turn(repo, 't32', sealed=sealed)
    assert sorted(tc.awaiting_swap(repo)[0]['swap']['paths']) == ['backend/m.py']
    assert swap_notice.settle(repo, generation('g2'), notify=notify, commit=commit) == [('t32', 'active')]
    assert '변경 1건이 운영에 올랐습니다: backend/m.py' in notes[-1][1]


def test_실리지_않는_경로를_기다리던_기록은_교체_없음으로_닫고_한_번_알린다(body, tmp_path):
    """고치기 전의 확정이 남긴 기록 — 시험 파일을 기다린다고 적혀 있다. 교체가 와도 오지 않아도 끝나지 않던 것."""
    repo, handler = body
    import generation_store as gens
    import swap_notice

    def state(name, failed=False):
        inventory = gens.execution_inventory(repo)
        folder = tmp_path / name
        if not failed:
            folder.mkdir()
            (folder / 'manifest.json').write_text(json.dumps({'generation': name, 'files': inventory['files']}))
        return {'generation': name, 'generation_dir': str(folder), 'failed_sources': (
            {inventory['digest']: {'outcome': 'boot_failed', 'note': 'ImportError'}} if failed else {})}

    def old_style(name, paths):                  # 봉인 나무의 경로를 전부 기다린다고 적던 옛 기록
        tc.mark_applied(repo, name, [], swap={'paths': {rel: tc.content_sha256(repo, rel) for rel in paths}, 'commit': 'abc'})

    notes = []
    notify = lambda record, text: notes.append((record['turn'], text))
    commit = lambda *_: ('c0ffee', '')
    with turn(repo, 't41'):
        call(handler, 'write_file', repo, path=str(repo / 'backend/test_n.py'), content='def test_n():\n    assert True\n')
        assert not call(handler, 'patch_op', repo, op='apply', reason='시험')['awaiting_swap']
        old_style('t41', ['backend/test_n.py'])
    tc.close_turn(repo, 't41', sealed=sealed)
    active = state('g1')
    assert [r['turn'] for r in tc.awaiting_swap(repo)] == ['t41']
    assert swap_notice.settle(repo, active, notify=notify, commit=commit) == [('t41', 'not_needed')]
    assert notes[-1][0] == 't41' and '세대 교체 없음' in notes[-1][1] and 'backend/test_n.py' in notes[-1][1]
    assert tc.awaiting_swap(repo) == []
    assert swap_notice.settle(repo, active, notify=notify, commit=commit) == [] and len(notes) == 1    # 통지는 한 번

    with turn(repo, 't42'):                      # 실리는 경로와 섞인 옛 기록 — 실리는 경로가 오르면 닫힌다
        call(handler, 'edit_file', repo, path='backend/m.py', old_string='X = 1', new_string='X = 42')
        call(handler, 'edit_file', repo, path='backend/test_n.py', old_string='True', new_string='1')
        assert call(handler, 'patch_op', repo, op='apply', reason='둘')['awaiting_swap']
        old_style('t42', ['backend/m.py', 'backend/test_n.py'])
    tc.close_turn(repo, 't42', sealed=sealed)
    assert swap_notice.settle(repo, active, notify=notify, commit=commit) == []           # 아직 교체 전
    assert swap_notice.settle(repo, state('g2'), notify=notify, commit=commit) == [('t42', 'active')]
    assert '변경 1건이 운영에 올랐습니다: backend/m.py' in notes[-1][1]

    with turn(repo, 't43'):                      # 남의 변경으로 후보가 실패해도, 시험 파일만 기다리던 턴의 탓으로 적지 않는다
        call(handler, 'edit_file', repo, path='backend/test_n.py', old_string='assert 1', new_string='assert 2')
        call(handler, 'patch_op', repo, op='apply', reason='시험 둘')
        old_style('t43', ['backend/test_n.py'])
    tc.close_turn(repo, 't43', sealed=sealed)
    (repo / 'backend/m.py').write_text('X = broken\n')
    failed = {**state('g2x', failed=True), 'generation': 'g2', 'generation_dir': str(tmp_path / 'g2')}
    assert swap_notice.settle(repo, failed, notify=notify, commit=commit) == [('t43', 'not_needed')]
    assert '실패' not in notes[-1][1] and (repo / 'backend/m.py').read_text() == 'X = broken\n'
