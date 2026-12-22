"""에이전트 턴의 셸·스크립트는 프로그램 원천에 쓰지 못한다(docs/SHELL_WRITE_BOUNDARY_DESIGN_2026_12_23.md)."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import boot_paths  # noqa: F401
import coding_process
import write_gate

pytestmark = pytest.mark.skipif(not coding_process.available(), reason='커널 격리는 macOS 에만 있다')


@pytest.fixture
def body(tmp_path, monkeypatch):
    """이름에 한글·공백·정규식 글자가 든 저장소 모양의 몸."""
    root = tmp_path / '몸 (사본)+1'
    for name in ('backend/base/api.py', 'scripts/build.py', 'frontend/src/a.ts', 'data/ibl_nodes_src/sense.yaml',
                 'data/packages/installed/tools/web/handler.py', 'data/packages/installed/tools/web/tool.json',
                 'data/ibl_nodes.yaml', 'mcp_server.py', 'data/scripts/mine.py', 'docs/a.md'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('old')
    (root / '.gitignore').write_text('__pycache__/\n*.db\ndata/packages/installed/tools/web/sites.json\nbackend/outputs/\nprojects/\n')
    (root / 'data/packages/installed/tools/web/sites.json').write_text('old')
    (root / 'backend/cache.db').write_text('old')
    (root / 'backend/outputs').mkdir()
    (root / 'backend/outputs/x').write_text('old')
    git = lambda *args: subprocess.run(['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                                       check=True, capture_output=True)
    git('init', '-q'); git('add', '-A'); git('commit', '-qm', 'one')
    monkeypatch.setattr(write_gate, 'source_root', lambda: str(root))
    monkeypatch.setattr(write_gate, 'turn', lambda: SimpleNamespace(task='t'))
    return root


def sh(root, command, cwd=None):
    return subprocess.run(coding_process.turn_command(['/bin/sh', '-c', command]), cwd=cwd or root,
                          capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize('command', [
    'echo x > backend/base/new.py',
    'echo x >> backend/base/api.py',
    'echo x > scripts/build.py',
    'echo x > frontend/src/a.ts',
    'echo x > data/ibl_nodes_src/sense.yaml',
    'echo x > data/packages/installed/tools/web/handler.py',
    'echo x > mcp_server.py',
    "sed -i '' s/old/new/ backend/base/api.py",
    'mv backend backend2',
    'echo x > projects_tmp && mv projects_tmp backend/base/api.py',
    'ln backend/base/api.py hard && echo x >> hard',
    'ln -s backend soft && echo x > soft/base/api.py',
    'nohup sh -c "sleep 0.2; echo x > backend/base/api.py"',
    f'{sys.executable} -c "open(\'backend/base/api.py\',\'w\').write(\'x\')"',
])
def test_program_sources_are_refused(body, command):
    before = {p: p.read_text() for p in body.rglob('*') if p.is_file() and '.git' not in p.parts}
    done = sh(body, command)
    assert done.returncode, done.stdout
    assert 'Operation not permitted' in done.stderr + done.stdout
    assert all(p.read_text() == text for p, text in before.items())
    assert not (body / 'backend/base/new.py').exists()


@pytest.mark.parametrize('command', [
    'mkdir -p projects/a && echo x > projects/a/b',
    'echo x > data/scripts/mine.py',
    'echo x > docs/a.md',
    'mkdir -p backend/base/__pycache__ && echo x > backend/base/__pycache__/a.pyc',
    'mkdir -p frontend/dist && echo x > frontend/dist/a.js',
    'echo x > data/packages/installed/tools/web/sites.json',
    'echo x > data/packages/installed/tools/web/.sites.json.12.tmp && mv data/packages/installed/tools/web/.sites.json.12.tmp data/packages/installed/tools/web/sites.json',
    'echo x > backend/cache.db-wal',
    'echo x > backend/outputs/y',
    'echo x > data/ibl_nodes.yaml',
    'echo x > data/packages/installed/tools/web/.tool.json.a1.tmp && mv data/packages/installed/tools/web/.tool.json.a1.tmp data/packages/installed/tools/web/tool.json',
    'git status --short && git log --oneline',
    '/bin/ps -p 1',
    "/usr/bin/sandbox-exec -p '(version 1)(allow default)' /usr/bin/true",
])
def test_ordinary_work_is_untouched(body, command):
    done = sh(body, command)
    assert done.returncode == 0, done.stderr


def test_outside_a_turn_nothing_is_wrapped(body, monkeypatch):
    monkeypatch.setattr(write_gate, 'turn', lambda: None)
    assert coding_process.turn_command(['/bin/echo', 'a']) == ['/bin/echo', 'a']
    assert coding_process.turn_write_rule() is None
    assert coding_process.write_note('Operation not permitted') == ''


def test_a_body_without_isolation_runs_as_before(body, monkeypatch):
    monkeypatch.setattr(coding_process, 'available', lambda: False)
    assert coding_process.turn_command(['/bin/echo', 'a']) == ['/bin/echo', 'a']


def test_held_command_is_refused_and_told_why(body, tmp_path, monkeypatch):
    import process_sessions
    from common.pkg_utils import load_singleton
    monkeypatch.setattr(process_sessions, 'check', lambda *a, **k: None)
    held = process_sessions.hold('echo x > backend/base/api.py; echo x > docs/a.md', str(body), timeout=30, shell='sh')
    assert (body / 'backend/base/api.py').read_text() == 'old'
    assert (body / 'docs/a.md').read_text() == 'x\n'
    from runtime_utils import get_source_root
    command = load_singleton(str(Path(get_source_root()) / 'data/packages/installed/tools/system_essentials/handler.py'),
                             'essentials_command')
    shown = json.loads(command.render_held(held, 30, structured=True))
    assert '파일 도구로 고치면' in shown['output']


def test_interactive_session_keeps_its_own_isolation(body, monkeypatch, tmp_path):
    """작업 폴더가 정본 루트인 세션도 원천은 못 쓰고, 세션이 원래 못 쓰던 바깥은 여전히 못 쓴다."""
    import process_sessions
    import time
    monkeypatch.setattr(process_sessions, 'check', lambda *a, **k: None)
    outside = tmp_path / 'outside'
    value = process_sessions.start(f'echo x > backend/base/api.py; echo x > "{outside}"; echo x > docs/a.md; echo end',
                                   str(body), shell='sh', yield_ms=5000)
    ref = value['task_ref']['task_id']
    for _ in range(100):
        if process_sessions.query(ref)['state'] not in ('queued', 'running'):
            break
        time.sleep(.05)
    assert (body / 'backend/base/api.py').read_text() == 'old'
    assert (body / 'docs/a.md').read_text() == 'x\n'
    assert not outside.exists()


def test_background_job_carries_the_rule_of_its_turn(body):
    """러너는 턴 밖의 프로세스라 규칙을 기록으로 받는다 — 같은 함수로 씌운다."""
    rule = coding_process.turn_write_rule()
    done = subprocess.run(coding_process.bounded(['/bin/sh', '-c', 'echo x > backend/base/api.py'], rule), cwd=body,
                          capture_output=True, text=True)
    assert done.returncode and (body / 'backend/base/api.py').read_text() == 'old'


def test_the_real_tree_compiles_and_is_quick():
    """지금 정본의 무시 목록으로 만든 규칙이 커널에 받아들여지고, 정본 원천에 닿지 않는다."""
    from runtime_utils import get_source_root
    root = str(get_source_root())
    rule = coding_process.program_write_rule(root)
    probe = Path(root) / 'backend' / f'.boundary-probe-{os.getpid()}'
    done = subprocess.run(coding_process.bounded(['/usr/bin/touch', str(probe)], rule), capture_output=True, text=True)
    assert 'Operation not permitted' in done.stderr and not probe.exists()


from test_conscious_supervisor import supervisor  # noqa: E402,F401


def test_the_cli_door_carries_the_active_turn(body, supervisor, monkeypatch, tmp_path):
    """CLI 실행자의 명령은 HTTP 로 다시 들어온다. 입구가 활성 턴을 잇지 않으면 경계가 걸리지 않는다."""
    import api_supervision
    import execution_turn
    import process_sessions
    from coding_store import CodingStore
    from providers.claude_code import ClaudeCodeProvider
    monkeypatch.setattr(write_gate, 'turn', execution_turn.current)      # 흉내 낸 턴이 아니라 실제 연결로 본다
    db = CodingStore(tmp_path / 'held-store')
    monkeypatch.setattr(process_sessions, 'store', lambda: db)
    monkeypatch.setattr(process_sessions, '_USER_SHELL', {'value': ('sh', {'PATH': '/usr/bin:/bin'})})
    monkeypatch.setattr(ClaudeCodeProvider, 'shell_door', classmethod(lambda cls: 'body'))
    monkeypatch.setattr('research_context.library_only', lambda: False)
    binding = execution_turn.Binding(SimpleNamespace(ai=None), 'worker', supervisor.task, aliases={'worker'})
    monkeypatch.setitem(execution_turn._sessions, supervisor.task, binding)
    done = api_supervision.dispatch('worker', supervisor.task, {
        'command': f"echo x > '{body}/backend/base/api.py'", 'timeout': 10}, command=True)
    assert done['success'] is False and '파일 도구로 고치면' in done['output'], done
    assert (body / 'backend/base/api.py').read_text() == 'old'
    assert execution_turn.current() is None


def test_the_note_reads_every_shell_spelling(body):
    assert coding_process.write_note('zsh:1: operation not permitted: a') == coding_process.WRITE_NOTE
    assert coding_process.write_note('sh: a: Operation not permitted') == coding_process.WRITE_NOTE
    assert coding_process.write_note('permission denied') == ''


def test_file_script_cannot_write_sources(body, tmp_path):
    import file_script
    work = tmp_path / 'work'
    work.mkdir()
    source = work / 'a.py'
    source.write_text(f"open({str(body / 'backend/base/api.py')!r}, 'w').write('x')")
    out = file_script.execute(source, b'{}', work)
    assert out['error']['code'] == 'SCRIPT_EXIT' and '파일 도구로 고치면' in out['error']['message']
    assert (body / 'backend/base/api.py').read_text() == 'old'


def test_background_runner_applies_the_rule(body, tmp_path):
    from runtime_utils import get_source_root
    runner = Path(get_source_root()) / 'data/packages/installed/tools/system_essentials/_bg_runner.py'
    script = tmp_path / 'a.py'
    script.write_text(f"import json; open({str(body / 'docs/a.md')!r}, 'w').write('ok'); "
                      f"open({str(body / 'backend/base/api.py')!r}, 'w').write('x')")
    job = tmp_path / 'job.json'
    job.write_text(json.dumps({'job_id': 'j', 'id': 'a', 'interpreter': sys.executable, 'script': str(script),
                               'log': str(tmp_path / 'log'), 'timeout': 30, 'stdin': None,
                               'write_rule': coding_process.turn_write_rule()}))
    subprocess.run([sys.executable, str(runner), str(job)], env={**os.environ, 'INDIEBIZ_API_PORT': '9'}, timeout=60)
    done = json.loads(job.read_text())
    assert done['status'] == 'failed' and 'write_rule' not in done
    assert (body / 'docs/a.md').read_text() == 'ok' and (body / 'backend/base/api.py').read_text() == 'old'
