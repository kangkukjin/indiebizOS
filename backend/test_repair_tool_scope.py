"""Owner registration, new regression tests and publication share one candidate."""
import json
import shlex
import subprocess
import sys
from pathlib import Path

import boot_paths  # noqa: F401
import api_repair_continuation  # noqa: F401 — bind real path accessor before fixture patches
import repair_execution_scope  # noqa: F401 — bind real authority before fixture patches
import pytest
from test_repair_staging import _load_handler, _make_repo
from test_conscious_supervisor import supervisor  # noqa: F401


def test_command_reads_live_edit_without_copying_project(repair):
    repo, wt, st, controller, call = repair
    project = repo / 'outputs/reports'
    assert call('write_file', {'path': str(project / 'value.txt'), 'content': 'EDITED'})['success']
    result = call('run_command', {'command': 'cat value.txt', 'cwd': str(project)})
    assert result['success'] and result['output'] == 'EDITED', result
    assert result['workspace'] == str(project)
    assert not (wt / 'outputs/reports/value.txt').exists()
    denied = call('run_command', {'command': 'echo changed > AGENTS.md', 'cwd': str(project)})
    assert not denied['success'] and not (project / 'AGENTS.md').exists(), denied
    escape = call('run_command', {'command': 'echo bad > ' + shlex.quote(str(repo / 'backend/test_existing.py')),
                                  'cwd': str(project)})
    assert not escape['success'], escape


def test_command_candidate_cwd_and_link_boundary(repair):
    repo, wt, st, controller, call = repair
    (wt / 'frontend/value.txt').write_text('CANDIDATE')
    result = call('run_command', {'command': 'cat value.txt', 'cwd': str(repo / 'frontend')})
    assert result['success'] and result['output'] == 'CANDIDATE', result
    (repo / 'outputs/reports/link').symlink_to(repo / 'backend', target_is_directory=True)
    result = call('run_command', {'command': 'pwd', 'cwd': str(repo / 'outputs/reports/link')})
    assert not result['success'], result


def test_live_command_preflight_and_hardlink_rejection(repair):
    import os
    repo, wt, st, controller, call = repair
    project = repo / 'outputs/reports'
    result = call('run_command', {'command': 'echo should-not-run > marker; if then', 'cwd': str(project)})
    assert not result['success'] and result['executed'] is False, result
    assert not (project / 'marker').exists()
    os.link(repo / 'backend/test_existing.py', project / 'linked.py')
    result = call('run_command', {'command': 'echo BAD > linked.py', 'cwd': str(project)})
    assert not result['success'] and '하드 링크' in result['error'], result


def test_command_location_never_grants_external_authority(repair, tmp_path):
    from code_analysis_scope import bind
    repo, wt, st, controller, call = repair
    outside = tmp_path / 'user-project'
    outside.mkdir()
    (outside / 'value').write_text('USER')
    args = {'command': 'cat value', 'cwd': str(outside)}
    assert not call('run_command', args)['success']
    with bind(outside, writable=False):
        assert not call('run_command', args)['success']
    with bind(outside, writable=True):
        result = call('run_command', args)
        assert result['success'] and result['output'] == 'USER', result


@pytest.mark.parametrize('live', [True, False])
def test_repair_session_reuses_target_and_quiesces(repair, monkeypatch, tmp_path, live):
    import time
    from process_sessions import query, quiesce_workspace
    repo, wt, st, controller, call = repair
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path / 'process-state'))
    project = repo / 'outputs/reports' if live else wt
    command = 'printf READY; cat'
    result = call('run_command', {'command': command, 'cwd': str(project), 'mode': 'session', 'request_id': 'once'})
    assert result.get('state') == 'running', result
    tid = result['task_ref']['task_id']
    try:
        assert result['execution']['root'] == str(project)
        again = call('run_command', {'command': command, 'cwd': str(project), 'mode': 'session', 'request_id': 'once'})
        assert again['task_ref']['task_id'] == tid
        query(tid, op='control', action='input', text='SAME_PROCESS', newline=True, request_id='input')
        value = query(tid, wait_ms=1000, cursor=result['cursor'])
        assert 'SAME_PROCESS' in str(value['output'])
        if live:
            quiesce_workspace(project)
        else:
            assert call('patch_op', {'op': 'discard'})['success']
            assert not wt.exists()
        assert query(tid)['state'] == 'cancelled'
        assert query(tid)['cleanup']['confirmed']
    finally:
        if query(tid)['state'] == 'running':
            query(tid, op='control', action='cancel', request_id='cleanup')


@pytest.fixture
def repair(tmp_path, monkeypatch, supervisor, live_turn):
    import repair_policy
    import workflow_store
    from thread_context import repair_workspace_scope
    repo = _make_repo(tmp_path / 'repo')
    (repo / 'frontend').mkdir()
    (repo / 'frontend/index.html').write_text('<html>fixture</html>')
    scripts = repo / 'data/scripts'
    scripts.mkdir(parents=True)
    (scripts / 'registry.yaml').write_text('{}\n')
    functions = repo / 'data/workflows'
    functions.mkdir()
    (repo / 'backend/test_existing.py').write_text('def test_existing(): assert True\n')
    for relative, content in {'data/guides/report.md': 'OLD GUIDE',
                              'outputs/reports/rules.md': 'OLD RULES',
                              'outputs/reports/ledger.json': '[]'}.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (repo / '.gitignore').write_text('.worktrees/\ndata/system_ai_state/\ndata/restart_control/\ndata/workflows/\ndata/scripts/registry.yaml.lock\n')
    for args in (['config', 'user.name', 'Test'], ['config', 'user.email', 'test@example.test'],
                 ['add', '.'], ['commit', '-qm', 'script fixture']):
        subprocess.run(['git', *args], cwd=repo, check=True)
    handler = _load_handler()
    st = handler._staging_mod()
    monkeypatch.setattr(handler, '_REPO_ROOT', repo)
    monkeypatch.setattr(handler, '_red_grant_active', lambda: True)
    monkeypatch.setattr(handler, '_staging_key', lambda: 'script-repair')
    monkeypatch.setattr(st, '_repair_owner', lambda: 'owner')
    # Bind the real accessor before patching runtime_utils: a first lazy import
    # inside this fixture must not retain its temporary repository after teardown.
    monkeypatch.setattr('model_resolver.get_base_path', lambda: repo)
    for name in ('get_base_path', 'get_source_root', 'get_code_root'):
        monkeypatch.setattr('runtime_utils.' + name, lambda: repo)
    monkeypatch.setattr(workflow_store, '_get_workflows_path', lambda: functions)
    monkeypatch.setenv('INDIEBIZ_FUNCTION_STORE_ROOT', str(functions))
    monkeypatch.setattr('repair_context.active', lambda: True)
    monkeypatch.setattr('red_report.current_owner', lambda: 'owner')
    monkeypatch.setattr('supervision_bus.current', lambda *args: supervisor)
    monkeypatch.setattr('red_apply._load_handler', lambda job: handler)
    from red_apply import _run_post_verify
    monkeypatch.setattr('red_apply._run_post_verify',
                        lambda root, command, **kw: _run_post_verify(root, command, live_read=False, **kw))
    supervisor.configure(repair_policy.direct_framing('Register a working calculator'), repair=True)
    supervisor.task = 'script-repair'
    session = st.ensure_session(str(repo), 'script-repair')
    session.update(program_policy=1, repair_policy=2)
    st._save_session(str(repo), session)
    wt = repo / session['worktree']
    ops = handler._load_sibling('script_ops')
    for name, value in {'_ROOT': repo, '_SCRIPT_DIR': scripts, '_REGISTRY': scripts / 'registry.yaml',
                        '_STATE': repo / 'data/system_ai_state/script_state.json',
                        '_RUN_DIR': repo / 'data/system_ai_state/script_runs',
                        '_JOB_DIR': repo / 'data/system_ai_state/script_jobs'}.items():
        monkeypatch.setattr(ops, name, value)
    from tool_context import ToolContext
    def call(name, args):
        result = handler.execute(args, ToolContext(str(repo), name, agent_id='system_ai'))
        return result if isinstance(result, dict) or name in {'read_file', 'edit_file'} else json.loads(result)
    call.handler = handler
    with repair_workspace_scope(str(wt)):
        yield repo, wt, st, supervisor, call


@pytest.mark.parametrize('limited', [False, True])
def test_public_turn_script_repair_edit_retry_and_candidate_separation(repair, monkeypatch, limited):
    import execution_turn
    import tool_loader
    from ibl_v2_entry import handle_request
    from script_workspace import request_scope, workspace
    from thread_context import actor_context
    repo, wt, st, controller, call = repair
    # Runtime state belongs to the fixture; executable vocabulary belongs to
    # the installed body, just as in a real repair candidate.
    body = Path(__file__).resolve().parents[1]
    (repo / 'data/vocabulary_policy.yaml').write_bytes((body / 'data/vocabulary_policy.yaml').read_bytes())
    monkeypatch.setattr('runtime_utils.get_code_root', lambda: body)
    monkeypatch.setattr('runtime_utils.get_source_root', lambda: body)
    monkeypatch.setattr('vocabulary_state.get_base_path', lambda: body)
    monkeypatch.setattr('ibl_registry._nodes_path', body / 'data/ibl_nodes.yaml')
    session = st.read_session(str(repo), 'script-repair')
    if limited:
        session['task_scope'] = {'paths': ['data/scripts/calculator.py']}
        st._save_session(str(repo), session)
    original = tool_loader.load_tool_handler
    monkeypatch.setattr(tool_loader, 'load_tool_handler', lambda name:
                        call.handler if name in {'patch_op', 'write_file', 'read_op', 'edit_file', 'script_op'}
                        else original(name))
    token = execution_turn._current.set(execution_turn.Binding(controller.runner, 'system_ai', 'script-repair'))
    source = ('import json, os\nfrom pathlib import Path\n'
              'data = json.load(__import__("sys").stdin)\n'
              'raise ValueError("repair me")\n'
              f'assert os.environ["INDIEBIZ_BASE_PATH"] == {str(wt)!r}\n'
              f'target = Path({str(repo / "backend/test_existing.py")!r})\n'
              'try:\n    target.write_text("FORBIDDEN")\n'
              'except PermissionError:\n    pass\n'
              'else:\n    raise AssertionError("live write escaped sandbox")\n'
              'Path(os.environ["INDIEBIZ_SCRIPT_RESULT"]).write_text(json.dumps(data))\n')
    try:
        with actor_context(agent_id='system_ai', task_id='script-repair', origin='user'), request_scope(repo, 'system_ai'):
            def run(code, inputs=None):
                return handle_request({'code': code, 'edition': 2, 'inputs': inputs or {}}, str(repo), 'system_ai')
            first = run('[self:write]{path:"~turn/probe.py",content:$source}; '
                        'return [self:script]{path:"~turn/probe.py",args:{items:[{n:2},{n:4}]}}', {'source': source})
            assert not first['success'] and first.get('diagnostic', {}).get('code') == 'SCRIPT_EXIT', json.dumps(first, ensure_ascii=False)
            work = workspace()
            assert work.is_relative_to(wt)
            assert 'repair me' in str(call('read_file', {'path': '~turn/probe.py'}))
            edited = run('[self:edit]{path:"~turn/probe.py",old_string:$old,new_string:""}',
                         {'old': 'raise ValueError("repair me")\n'})
            assert edited['success'], edited
            second = run('$v=[self:script]{path:"~turn/probe.py",args:{items:[{n:2},{n:4}]}}; '
                         'return $v.items >> [table:filter]{where:($r)=>$r.n>2}')
            assert second['success'] and second['value'] == [{'n': 4}], second
            cancelled = handle_request({'code': '[self:script]{path:"~turn/probe.py"}', 'edition': 2},
                                       str(repo), 'system_ai', cancel_check=lambda: True)
            assert not cancelled['success'] and cancelled['diagnostic']['code'] == 'CANCELLED', cancelled
            assert len(list((work.parent / 'executions').glob('*/meta.json'))) == 2
            assert (repo / 'backend/test_existing.py').read_text() == 'def test_existing(): assert True\n'
            current = st.read_session(str(repo), 'script-repair')
            st._candidate.collect(str(repo), current)
            assert not current['files'], current['files']
            assert not (repo / 'data/script_runs').exists()
    finally:
        execution_turn._current.reset(token)


@pytest.fixture
def repair_turn(repair):
    import execution_turn
    from script_workspace import request_scope, workspace
    from thread_context import actor_context
    repo, wt, st, controller, call = repair
    token = execution_turn._current.set(execution_turn.Binding(controller.runner, 'system_ai', 'script-repair'))
    try:
        with actor_context(agent_id='system_ai', task_id='script-repair'), request_scope(repo, 'system_ai'):
            yield (*repair, workspace())
    finally:
        execution_turn._current.reset(token)


def test_turn_file_operations_do_not_invalidate_or_publish_candidate(repair_turn):
    repo, wt, st, controller, call, work = repair_turn
    before = st.read_session(str(repo), 'script-repair')
    made = call('write_file', {'path': '~turn/a.py', 'content': 'VALUE = 1\n'})
    assert made['success'] and not made.get('staged'), made
    assert call('read_file', {'path': made['path']}) == 'VALUE = 1\n'
    edit = call('edit_file', {'path': '~turn/a.py', 'old_string': '1', 'new_string': '2'})
    assert 'staged' not in edit and (work / 'a.py').read_text() == 'VALUE = 2\n', edit
    for name, args in [
        ('make_directory', {'path': '~turn/sub'}),
        ('copy_path', {'src': '~turn/a.py', 'dest': '~turn/sub/b.py'}),
        ('move_path', {'src': '~turn/sub/b.py', 'dest': '~turn/sub/c.py'}),
        ('delete_path', {'path': '~turn/sub/c.py'}),
    ]:
        result = call(name, args)
        assert result.get('success', True) and not result.get('staged') and not result.get('error'), result
    assert not (work / 'sub/c.py').exists()
    assert st.read_session(str(repo), 'script-repair') == before
    assert not (repo / 'data/script_runs').exists()


@pytest.mark.parametrize('kind', ['other_turn', 'receipt', 'live', 'symlink', 'parent_link', 'hardlink', 'escape'])
def test_turn_ownership_rejects_foreign_records_and_links_before_mutation(repair_turn, kind):
    import os
    repo, wt, st, controller, call, work = repair_turn
    assert call('write_file', {'path': '~turn/good.py', 'content': 'ORIGINAL'})['success']
    target = {
        'other_turn': work.parent.parent / 'another-scope/work/private.py',
        'receipt': work.parent / 'executions/id/meta.json',
        'live': repo / work.relative_to(wt) / 'private.py',
    }.get(kind)
    if target:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('PRIVATE')
        requested = str(target)
    elif kind == 'escape':
        target = work.parent / 'scope.json'
        requested = '~turn/../scope.json'
    else:
        target = work / 'good.py'
        if kind == 'parent_link':
            (work / 'linked').symlink_to(work, target_is_directory=True)
            requested = '~turn/linked/good.py'
        elif kind == 'symlink':
            (work / 'link.py').symlink_to(target)
            requested = str(work / 'link.py')
        else:
            os.link(target, work / 'link.py')
            requested = '~turn/link.py'
    before = target.read_bytes()
    result = call('write_file', {'path': requested, 'content': 'FORBIDDEN'})
    assert not result.get('success', True), result
    assert target.read_bytes() == before
    result = call('read_file', {'path': requested})
    assert 'PRIVATE' not in result


def test_turn_mixed_transfer_checks_destination_and_limited_source(repair_turn):
    repo, wt, st, controller, call, work = repair_turn
    assert call('write_file', {'path': '~turn/helper.py', 'content': 'VALUE = 1\n'})['success']
    session = st.read_session(str(repo), 'script-repair')
    session['task_scope'] = {'paths': ['data/scripts/calculator.py']}
    st._save_session(str(repo), session)
    for dest in ['data/scripts/forbidden.py', 'backend/base/script_workspace.py',
                 str(work.parent / 'executions/forged.json')]:
        result = call('move_path', {'src': '~turn/helper.py', 'dest': dest})
        assert not result['success'], result
        assert (work / 'helper.py').exists()
    # A permitted implementation is still staged, while scratch remains private.
    result = call('copy_path', {'src': '~turn/helper.py', 'dest': 'data/scripts/calculator.py'})
    assert result['success'] and result['staged'], result
    assert not (repo / 'data/scripts/calculator.py').exists()
    session = st.read_session(str(repo), 'script-repair')
    assert {row['rel'] for row in session['files'].values()} == {'data/scripts/calculator.py'}
    (wt / 'data/scripts/outside.py').write_text('OUTSIDE')
    result = call('move_path', {'src': 'data/scripts/outside.py', 'dest': '~turn/outside.py'})
    assert not result['success'] and (wt / 'data/scripts/outside.py').exists(), result
    assert not (work / 'outside.py').exists()


def test_turn_batch_copy_validates_all_local_sources_before_copying(repair_turn):
    repo, wt, st, controller, call, work = repair_turn
    assert call('write_file', {'path': '~turn/a.py', 'content': 'GOOD'})['success']
    private = work.parent / 'executions/receipt.json'
    private.parent.mkdir()
    private.write_text('PRIVATE')
    result = call('copy_path', {'dest': '~turn/batch', '_prev_result': {
        'items': [{'path': '~turn/a.py'}, {'file': str(private)}]}})
    assert not result['success'], result
    assert not (work / 'batch').exists()
    result = call('copy_path', {'dest': '~turn/batch', '_prev_result': {
        'items': [{'path': '~turn/a.py'}]}})
    assert result['success'] and not result.get('staged'), result
    assert (work / 'batch/a.py').read_text() == 'GOOD'


@pytest.mark.parametrize('limited', [False, True])
def test_registered_script_can_read_current_turn_args_file(repair_turn, limited):
    repo, wt, st, controller, call, work = repair_turn
    result = call('write_file', {'path': 'data/scripts/calculator.py',
        'content': 'import json,sys\nprint(json.dumps(json.load(sys.stdin)))\n'})
    assert result['success'], result
    result = call('script_op', {'op': 'register', 'id': 'calculator', 'path': 'data/scripts/calculator.py'})
    assert result['success'], result
    if limited:
        session = st.read_session(str(repo), 'script-repair')
        session['task_scope'] = {'paths': ['data/scripts/calculator.py']}
        st._save_session(str(repo), session)
    assert call('write_file', {'path': '~turn/input.json', 'content': '{"n":42}'})['success']
    result = call('script_op', {'op': 'run', 'id': 'calculator', 'args_file': '~turn/input.json', '_ibl_edition': 2})
    assert result['success'] and result['value'] == {'n': 42}, result
    forbidden = work.parent / 'executions/input.json'
    forbidden.parent.mkdir(parents=True, exist_ok=True)
    forbidden.write_text('{"n":99}')
    result = call('script_op', {'op': 'run', 'id': 'calculator', 'args_file': str(forbidden)})
    assert not result['success'], result


@pytest.mark.parametrize('restriction', ['cancelled', 'activation', 'nonowner', 'nodes'])
def test_turn_file_operations_keep_authority_and_lifetime(repair_turn, monkeypatch, restriction):
    import principal
    from contextlib import nullcontext
    repo, wt, st, controller, call, work = repair_turn
    if restriction == 'cancelled':
        monkeypatch.setattr('repair_continuation.cancelled', lambda *a: True)
    elif restriction == 'activation':
        monkeypatch.setattr('repair_context.activation_only', lambda: True)
    elif restriction == 'nodes':
        monkeypatch.setattr('thread_context.get_allowed_nodes', lambda: ['self'])
    with principal.narrow(principal.ANONYMOUS) if restriction == 'nonowner' else nullcontext():
        result = call('write_file', {'path': '~turn/no.py', 'content': 'FORBIDDEN'})
        assert not result['success'], result
    assert not (work / 'no.py').exists()


def test_warehouse_publication_uses_live_file_owner_and_preserves_boundaries(repair, monkeypatch):
    repo, wt, st, controller, call = repair
    target = '공유창고/0/게임들/1942.html'
    source = 'outputs/reports/game.html'
    monkeypatch.setattr(st, 'ensure_session', lambda *a: pytest.fail('content needs no new workspace'))
    assert call('write_file', {'path': source, 'content': '<html>new game</html>'})['success']
    result = call('copy_path', {'src': source, 'dest': target})
    assert result['success'], result
    assert call('read_file', {'path': target}) == '<html>new game</html>'
    result = call('write_file', {'path': target, 'content': '<html>updated</html>'})
    assert result['success'] and not result.get('staged'), result
    assert (repo / target).read_text() == '<html>updated</html>'
    assert not (wt / target).exists()
    session = st.read_session(str(repo), 'script-repair')
    session['task_scope'] = {'paths': ['data/scripts/calculator.py']}
    st._save_session(str(repo), session)
    assert not call('write_file', {'path': target, 'content': 'OUTSIDE SCOPE'})['success']
    session.pop('task_scope')
    st._save_session(str(repo), session)
    link = repo / '공유창고/0/linked.py'
    link.symlink_to(repo / 'backend/test_existing.py')
    assert not call('write_file', {'path': str(link), 'content': 'ESCAPE'})['success']
    assert not call('move_path', {'src': target, 'dest': 'backend/moved.py'})['success']
    assert (repo / target).read_text() == '<html>updated</html>'


@pytest.mark.parametrize('target', ['projects/창업/outputs/survey-design-lab/index.html',  # 에피소드 6230
                                    'helper/shell_preflight.go'])                          # 에피소드 6053
def test_repair_turn_writes_ownerless_paths_live_like_an_ordinary_turn(repair, monkeypatch, target):
    """수리 턴이 평소 턴보다 적게 건드리지 않는다. 주인 없는 경로는 사본도 적용도 필요 없다."""
    repo, wt, st, controller, call = repair
    folder = (repo / target).parent
    with monkeypatch.context() as patch:
        patch.setattr(st, 'ensure_session', lambda *a: pytest.fail('content needs no new workspace'))
        assert call('patch_op', {'op': 'status', 'path': target})['items'][0]['route'] == 'file'
        result = call('write_file', {'path': target, 'content': 'NEW'})
        assert result['success'] and not result.get('staged'), result
        assert (repo / target).read_text() == 'NEW' and not (wt / target).exists()
        result = call('run_command', {'command': 'cat ' + shlex.quote(Path(target).name) + ' && echo MADE > made.txt',
                                      'cwd': str(folder)})
        assert result['success'] and result['output'] == 'NEW', result
        assert result['workspace'] == str(folder) and (folder / 'made.txt').read_text() == 'MADE\n'
    # 그 폴더 안에서도 지침 파일 이름은 여전히 보호된다 — 파일 도구로도, 명령으로도.
    assert not call('write_file', {'path': str(folder / 'AGENTS.md'), 'content': 'FORGED'})['success']
    assert not call('run_command', {'command': 'echo FORGED > AGENTS.md', 'cwd': str(folder)})['success']
    assert not (folder / 'AGENTS.md').exists()


@pytest.mark.parametrize('cwd', ['data', 'data/packages/installed/tools/sample'])
def test_folder_holding_programs_still_runs_in_the_candidate(repair, cwd):
    """프로그램 구역을 품은 폴더·구역 안의 폴더에서 도는 명령은 정본이 아니라 사본에서 돈다."""
    repo, wt, st, controller, call = repair
    (repo / cwd).mkdir(parents=True, exist_ok=True), (wt / cwd).mkdir(parents=True, exist_ok=True)
    (repo / cwd / 'where.txt').write_text('LIVE'), (wt / cwd / 'where.txt').write_text('CANDIDATE')
    result = call('run_command', {'command': 'cat where.txt && echo MADE > made.txt', 'cwd': str(repo / cwd)})
    assert result['success'] and result['output'] == 'CANDIDATE', result
    assert not (repo / cwd / 'made.txt').exists()


def test_document_and_ledger_edits_reach_live_owner_without_code_completion(repair, monkeypatch):
    from repair_readiness import requires_code_receipts
    from thread_context import get_repair_workspace
    repo, wt, st, controller, call = repair
    # A code workspace already exists, as in a resumed REPAIR turn. Its tracked
    # guide must not hide the newly edited live guide from subsequent reads.
    monkeypatch.setattr(st, 'ensure_session', lambda *a: pytest.fail('document needs no code workspace'))
    for path in ('data/guides/report.md', str(repo / 'outputs/reports/rules.md')):
        result = call('write_file', {'path': path, 'content': 'NEW CONTENT'})
        assert result['success'] and not result.get('staged'), result
        assert call('read_file', {'path': path}) == 'NEW CONTENT'
    result = call('edit_file', {'path': '~workspace/data/guides/report.md',
                                'old_string': 'NEW CONTENT', 'new_string': 'FINAL GUIDE'})
    assert 'Successfully edited' in result, result
    assert (repo / 'data/guides/report.md').read_text() == 'FINAL GUIDE'
    assert (wt / 'data/guides/report.md').read_text() == 'OLD GUIDE'
    result = call('ledger_op', {'op': 'append', 'path': '~workspace/outputs/reports/ledger.json',
                                'item': {'id': 'new', 'decision': 'keep'}})
    assert result['success'], result
    rows = call('ledger_op', {'op': 'select', 'path': 'outputs/reports/ledger.json'})
    assert rows['items'][0]['id'] == 'new'
    assert (wt / 'outputs/reports/ledger.json').read_text() == '[]'
    assert get_repair_workspace() == str(wt)  # restore caller's code scope
    assert not requires_code_receipts(controller)


def test_single_boundary_change_controls_query_write_and_restoration(repair, monkeypatch):
    import program_boundary as policy
    from thread_context import get_repair_workspace
    repo, wt, st, controller, call = repair
    path = 'data/guides/report.md'
    assert call('patch_op', {'op': 'status', 'path': path})['items'][0]['route'] == 'file'
    with monkeypatch.context() as patch:
        patch.setitem(policy.CORE_PREFIXES, path, 'new protected contract')
        assert call('patch_op', {'op': 'status', 'path': path})['items'][0]['route'] == 'deny'
        result = call('write_file', {'path': path, 'content': 'FORBIDDEN'})
        assert not result['success'], result
        assert (repo / path).read_text() == (wt / path).read_text() == 'OLD GUIDE'
    assert get_repair_workspace() == str(wt)
    result = call('write_file', {'path': path, 'content': 'ALLOWED'})
    assert result['success'], result
    result = call('write_file', {'path': 'data/scripts/later.py', 'content': 'VALUE = 1'})
    assert result['success'] and result['staged'], result
    assert not (repo / 'data/scripts/later.py').exists()


@pytest.mark.parametrize('path', ['docs/AGENTS.md', 'outputs/.env',
                                'data/scripts/registry.yaml',
                                'data/system_ai_state/install_approvals.json'])
def test_file_owner_route_never_opens_protected_or_managed_ledger(repair, path):
    repo, wt, st, controller, call = repair
    result = call('ledger_op', {'op': 'append', 'path': path, 'item': {'id': 'forged'}})
    assert not result['success'], result
    assert not (repo / path).exists() or (repo / path).read_text() == '{}\n'


def test_document_route_checks_scope_links_and_mixed_moves_before_writing(repair, monkeypatch):
    repo, wt, st, controller, call = repair
    path = 'data/guides/report.md'
    session = st.read_session(str(repo), 'script-repair')
    session['task_scope'] = {'paths': ['data/scripts/calculator.py']}
    st._save_session(str(repo), session)
    result = call('write_file', {'path': path, 'content': 'OUTSIDE SCOPE'})
    assert not result['success'] and '범위 밖' in result['error'], result
    session.pop('task_scope')
    st._save_session(str(repo), session)
    (repo / 'outputs/link.md').symlink_to(repo / 'backend/test_existing.py')
    result = call('write_file', {'path': 'outputs/link.md', 'content': 'BROKEN'})
    assert not result['success'], result
    result = call('move_path', {'src': path, 'dest': 'backend/moved.py'})
    assert not result['success'], result
    assert (repo / path).read_text() == 'OLD GUIDE'
    assert not (repo / 'backend/moved.py').exists()


@pytest.mark.parametrize('directory', [False, True])
@pytest.mark.parametrize('source_key,dest_key', [('src', 'dest'), ('source', 'destination')])
def test_copy_reads_hardlinked_source_without_granting_writes(repair, directory, source_key, dest_key):
    import os
    repo, wt, st, controller, call = repair
    source = repo / 'outputs/reports/source'
    source.mkdir()
    original = source / 'value.txt'
    original.write_text('ORIGINAL')
    alias = repo / 'outputs/reports/snapshot.txt'
    os.link(original, alias)
    requested = source if directory else original
    destination = repo / 'outputs/reports/copied'
    payload = {source_key: str(requested), dest_key: str(destination)}
    result = call('copy_path', payload)
    assert result['success'], result
    copied = destination / 'value.txt' if directory else destination
    assert copied.read_text() == 'ORIGINAL' and copied.stat().st_nlink == 1
    assert call('write_file', {'path': str(copied), 'content': 'INDEPENDENT'})['success']
    assert original.read_text() == alias.read_text() == 'ORIGINAL'
    assert not call('write_file', {'path': str(original), 'content': 'BAD'})['success']
    assert not call('move_path', {**payload, dest_key: str(destination) + '-moved'})['success']
    denied = call('copy_path', {source_key: str(copied), dest_key: str(alias), 'if_exists': 'overwrite'})
    assert not denied['success'], denied
    assert original.read_text() == alias.read_text() == 'ORIGINAL'


def test_copy_source_directory_still_checks_protected_children_before_writes(repair):
    repo, wt, st, controller, call = repair
    source = repo / 'outputs/reports/source'
    source.mkdir()
    (source / 'a.txt').write_text('NORMAL')
    (source / 'AGENTS.md').write_text('PROTECTED')
    destination = repo / 'outputs/reports/copied'
    result = call('copy_path', {'src': str(source), 'dest': str(destination)})
    assert not result['success'], result
    assert not destination.exists()


def test_file_owned_edit_made_inside_the_candidate_is_refused_until_it_is_live(repair):
    """에피소드 6053: 실행자가 사본 셸에서 helper/ 를 백엔드 코드와 함께 고쳤고 적용이 거절됐다.
    거절은 다음 행동을 말해야 하고, 그 파일을 정본에 두면 후보에서 빠져야 한다."""
    repo, wt, st, controller, call = repair
    result = call('write_file', {'path': 'data/scripts/later.py', 'content': 'VALUE = 1\n'})
    assert result['success'] and result['staged'], result
    (wt / 'helper').mkdir()
    (wt / 'helper/shell_preflight.go').write_text('package helper // NEW')   # 사본 셸의 편집
    session = st.read_session(str(repo), 'script-repair')
    with pytest.raises(PermissionError, match='정본에서 고친다.*helper/shell_preflight.go'):
        st._candidate.collect(str(repo), session)
    result = call('copy_path', {'src': str(wt / 'helper/shell_preflight.go'), 'dest': 'helper/shell_preflight.go'})
    assert result['success'], result
    assert (repo / 'helper/shell_preflight.go').read_text() == 'package helper // NEW'
    session = st.read_session(str(repo), 'script-repair')
    st._candidate.collect(str(repo), session)
    assert [r['rel'] for r in session['files'].values()] == ['data/scripts/later.py']


def test_explicit_candidate_artifact_stays_staged(repair):
    repo, wt, st, controller, call = repair
    # Only ignored candidate artifacts can be registered for code delivery.
    with (repo / '.git/info/exclude').open('a') as stream:
        stream.write('outputs/delivery/\n')
    path = 'outputs/delivery/readme.txt'
    result = call('write_file', {'path': str(wt / path), 'content': 'WITH CODE'})
    assert result['success'] and result['staged'], result
    assert not (repo / path).exists()
    session = st.read_session(str(repo), 'script-repair')
    st._candidate.register_artifacts(str(repo), session, [path])
    st._candidate.collect(str(repo), session)
    assert path in session['artifact_paths']


def test_resumed_document_work_preserves_criteria_without_repeating_code_apply(repair):
    import copy
    import repair_continuation as journal
    from repair_readiness import completion_error
    repo, wt, st, controller, call = repair
    row = {'task_id': 'script-repair', 'root_task_id': 'script-repair',
           'staging_task_id': 'script-repair', 'phase': 'execution',
           'worktree': str(wt), 'authorized_origin': 'user',
           'criteria_contract': {'criteria': [{'id': 'C1', 'text': '개정 가이드의 운영 조회'}]},
           'next_instruction': '기존 조사와 기준을 보존해 문서 개정을 완료한다'}
    before = copy.deepcopy(row)
    with journal.resuming(row):
        result = call('write_file', {'path': 'data/guides/report.md', 'content': 'RESUMED GUIDE'})
        assert result['success'] and not result.get('staged'), result
        assert call('read_file', {'path': 'data/guides/report.md'}) == 'RESUMED GUIDE'
        assert completion_error(controller) is None
    assert row == before


def test_document_only_turn_does_not_create_repair_session(repair, monkeypatch):
    import system_tools
    from thread_context import repair_workspace_scope
    repo, wt, st, controller, call = repair
    record = repo / 'data/system_ai_state/repair_sessions/script-repair.json'
    record.unlink()
    monkeypatch.setattr(st, 'ensure_session', lambda *a: pytest.fail('unexpected code session'))
    result = call('write_file', {'path': 'data/guides/report.md', 'content': 'NO CODE SESSION'})
    assert result['success'], result
    assert call('read_file', {'path': 'data/guides/report.md'}) == 'NO CODE SESSION'
    assert not record.exists()
    # Exercise the real outer dispatcher, whose lazy scope used to create a
    # candidate before the file owner had seen any target path.
    monkeypatch.setattr(system_tools, 'load_tool_handler', lambda name: call.handler)
    monkeypatch.setattr('tool_loader.load_tool_handler', lambda name: call.handler)
    monkeypatch.setattr('repair_execution_scope.active', lambda: True)
    with repair_workspace_scope(None):
        result = system_tools.execute_tool('write_file',
            {'path': 'data/guides/report.md', 'content': 'DISPATCHED CONTENT'},
            str(repo), agent_id='worker')
    assert json.loads(result)['success'], result
    assert (repo / 'data/guides/report.md').read_text() == 'DISPATCHED CONTENT'
    assert not record.exists()


@pytest.mark.parametrize('restriction', ['cancelled', 'activation'])
def test_document_route_preserves_turn_lifetime_restrictions(repair, monkeypatch, restriction):
    repo, wt, st, controller, call = repair
    if restriction == 'cancelled':
        monkeypatch.setattr('repair_continuation.current', lambda: {'root_task_id': 'cancelled-task'})
        monkeypatch.setattr('repair_continuation.cancelled', lambda *a: True)
    else:
        monkeypatch.setattr('repair_context.activation_only', lambda: True)
    result = call('write_file', {'path': 'data/guides/report.md', 'content': 'MUST NOT WRITE'})
    assert not result['success'], result
    assert (repo / 'data/guides/report.md').read_text() == 'OLD GUIDE'


def test_document_folder_operation_cannot_remove_nested_protected_contract(repair):
    repo, wt, st, controller, call = repair
    protected = repo / 'outputs/reports/AGENTS.md'
    protected.write_text('KEEP CONTRACT')
    result = call('delete_path', {'path': 'outputs/reports', 'recursive': True})
    assert not result['success'], result
    assert protected.read_text() == 'KEEP CONTRACT'


def script_candidate(repair):
    repo, wt, st, controller, call = repair
    code = 'import json\nprint(json.dumps({"value": 42}))\n'
    assert call('write_file', {'path': 'data/scripts/fresh.py', 'content': code})['success']
    result = call('script_op', {'op': 'register', 'id': 'fresh',
                              'path': 'data/scripts/fresh.py', 'expected_revision': ''})
    assert result['success'] and result['staged'] and not result['applied'], result
    return result


def test_registered_candidate_accepts_new_test_checks_and_commits(repair, monkeypatch):
    repo, wt, st, controller, call = repair
    script_candidate(repair)
    assert (repo / 'data/scripts/registry.yaml').read_text() == '{}\n'
    source = ('import json,subprocess,sys\nfrom pathlib import Path\n'
              'def test_new_behavior():\n'
              ' result=subprocess.check_output([sys.executable,"data/scripts/fresh.py"],text=True)\n'
              ' assert json.loads(result)=={"value":42}\n')
    result = call('write_file', {'path': 'backend/test_fresh_script.py', 'content': source})
    assert result['success'], result
    monkeypatch.setattr(st, '_schedule_deferred_apply', lambda *a: pytest.fail('unnecessary worker restart'))
    # Use the actual apply entry point: plan, gates, owner publication, live
    # probe and exact commit. No preparation result or activation is mocked.
    result = st.op_apply({'_repo_root': str(repo), '_grant_key': 'script-repair',
        'verification_plan': [{'criterion_id': 'C1', 'command': shlex.quote(sys.executable) +
                               ' -m pytest backend/test_fresh_script.py'}],
        'active_verify_cmd': shlex.quote(sys.executable) + ' data/scripts/fresh.py'})
    session = st.read_session(str(repo), 'script-repair')
    assert result['success'] and result['activated'] and not result['restart_required'], json.dumps(result, ensure_ascii=False)
    assert session['activation_checks']['active_verify_cmd']['state'] == 'passed'
    assert st._candidate.active_generation_bytes(repo, session)[0] == 'matched'
    from repair_readiness import program_published
    assert program_published(repo, session)
    assert subprocess.check_output([sys.executable, str(repo / 'data/scripts/fresh.py')], text=True).strip() == '{"value": 42}'
    assert 'fresh' in (repo / 'data/scripts/registry.yaml').read_text()
    # The committed test is part of this exact repair, not a weakened old test.
    assert subprocess.check_output(['git', 'show', result['commit']['commit'] + ':backend/test_fresh_script.py'], cwd=repo).decode() == source


@pytest.mark.parametrize('path', ['backend/conftest.py', 'data/scripts/registry.yaml'])
def test_protected_write_is_rejected_before_mutation_and_does_not_poison_candidate(repair, path):
    repo, wt, st, controller, call = repair
    script_candidate(repair)
    before = (wt / path).read_bytes() if (wt / path).exists() else None
    result = call('write_file', {'path': path, 'content': 'broken'})
    assert not result['success'], result
    assert ((wt / path).read_bytes() if (wt / path).exists() else None) == before
    st._candidate.collect(str(repo), st.read_session(str(repo), 'script-repair'))


def test_manual_registry_edit_cannot_borrow_an_owner_receipt(repair):
    repo, wt, st, controller, call = repair
    script_candidate(repair)
    (wt / 'data/scripts/registry.yaml').write_text('forged: {}\n')
    with pytest.raises(PermissionError, match='직접 변경'):
        st._candidate.collect(str(repo), st.read_session(str(repo), 'script-repair'))


def test_failed_registration_preserves_receipt_and_candidate(repair):
    repo, wt, st, controller, call = repair
    script_candidate(repair)
    before = (wt / 'data/scripts/registry.yaml').read_bytes()
    original = st.read_session(str(repo), 'script-repair')['managed_files']
    result = call('script_op', {'op': 'register', 'id': 'fresh',
                              'path': 'data/scripts/fresh.py', 'expected_revision': 'stale'})
    assert not result['success'], result
    session = st.read_session(str(repo), 'script-repair')
    assert session['managed_files'] == original
    assert (wt / 'data/scripts/registry.yaml').read_bytes() == before
    st._candidate.collect(str(repo), session)
    # A second official change replaces the exact receipt, rather than creating
    # permission for arbitrary registry edits.
    result = call('script_op', {'op': 'register', 'id': 'fresh',
                              'path': 'data/scripts/fresh.py', 'description': 'revised'})
    assert result['success'], result
    session = st.read_session(str(repo), 'script-repair')
    st._candidate.collect(str(repo), session)
    assert session['managed_files'] != original


def test_failed_managed_operation_rolls_back_partial_resource_write(repair):
    from test_repair_workspace_completion import module
    repo, wt, st, controller, call = repair
    script_candidate(repair)
    path = wt / 'data/scripts/registry.yaml'
    before = path.read_bytes()
    def fail():
        path.write_text('partial: {}\n')
        raise OSError('publication interrupted')
    with pytest.raises(OSError, match='interrupted'):
        module('repair_tool_scope').managed_write(st, str(repo), 'script-repair', fail)
    assert path.read_bytes() == before
    st._candidate.collect(str(repo), st.read_session(str(repo), 'script-repair'))


def test_managed_write_rolls_back_out_of_scope_registry_change(repair):
    import yaml
    from test_repair_workspace_completion import module
    repo, wt, st, controller, call = repair
    script_candidate(repair)
    session = st.read_session(str(repo), 'script-repair')
    session['task_scope'] = {'paths': ['data/scripts/fresh.py']}
    st._save_session(str(repo), session)
    path = wt / 'data/scripts/registry.yaml'
    before = path.read_bytes()
    def change_outside():
        registry = yaml.safe_load(before)
        registry['outside'] = {'file': 'other.py'}
        path.write_text(yaml.safe_dump(registry))
        return {'success': True}
    with pytest.raises(PermissionError, match='범위 밖'):
        module('repair_tool_scope').managed_write(st, str(repo), 'script-repair', change_outside)
    assert path.read_bytes() == before
    assert st.read_session(str(repo), 'script-repair')['managed_files'] == session['managed_files']


def test_bound_execution_maintains_tests_in_the_same_candidate(repair):
    import execution_turn
    repo, wt, st, controller, call = repair
    token = execution_turn._current.set(execution_turn.Binding(controller.runner, 'worker', 'script-repair'))
    try:
        result = call('write_file', {'path': 'backend/test_bound_script.py',
                                    'content': 'def test_value(): assert 1 + 1 == 2\n'})
        assert result['success'], result
        assert not (repo / 'backend/test_bound_script.py').exists()
        original = (repo / 'backend/test_existing.py').read_bytes()
        changed = call('write_file', {'path': 'backend/test_existing.py',
                                      'content': 'def test_existing(): assert 2 == 2\n'})
        assert changed['success'], changed
        assert (repo / 'backend/test_existing.py').read_bytes() == original
        assert not call('write_file', {'path': 'backend/base/program_boundary.py', 'content': 'bypass'})['success']
    finally:
        execution_turn._current.reset(token)


@pytest.mark.parametrize("owner", [True, False])
def test_noncore_repair_pipeline_reaches_registration_apply_and_commit(repair, monkeypatch, owner):
    """사용자가 #repair 로 정한 수리는 의식이 needs_repair:false 라 해도 적용까지 간다.

    옛 false 분기(~2026-11-03)는 이 실행자를 apply 에서 세웠다. 분류가 추측한 수리만 의식이
    바로잡는다(program_boundary.repair_declined) — 사용자가 정한 길은 그대로다.
    """
    import associative_recall
    import red_grant
    import thread_context as tc
    from agent_pipeline import CognitivePipelineMixin
    from test_conscious_supervisor import verdict
    repo, wt, st, controller, call = repair
    handler = __import__('red_apply')._load_handler({'repo': str(repo)})
    monkeypatch.setattr(handler, '_red_grant_active',
                        lambda: red_grant.active_grant(task_id=tc.get_current_task_id()))
    monkeypatch.setattr('principal.is_owner', lambda: owner)
    framing = {**controller.framing, 'needs_repair': False}

    class Runner(CognitivePipelineMixin):
        config = {'name': 'worker', 'id': 'worker'}
        project_path = repo
        _associate = associative_recall.stub()
        _decide_request_type = lambda *a: ('REPAIR', None)
        _tag_override = lambda *a: 'REPAIR'
        _run_consciousness_or_reuse = lambda *a, **kw: framing
        _consciousness_clarification = lambda *a: None
        _extract_achievement_criteria = lambda *a: ''
        _load_role = lambda self: ''
        _build_system_prompt_split = lambda *a: ('stable', '')
        _apply_consciousness_to_history = lambda self, history, co: history
        _after_response_async = lambda *a, **kw: None

    results = []
    def execute(**kwargs):
        if not owner:
            assert not red_grant.active_grant(task_id='script-repair')
            assert not controller.repair_granted
            assert not call('patch_op', {'op': 'apply'})['success']
            yield {'type': 'final', 'content': '소유자 실행 권한 없음'}
            return
        assert red_grant.active_grant(task_id='script-repair')
        assert controller.repair_granted
        script_candidate(repair)
        source = ('import json,subprocess,sys\n'
                  'def test_value():\n'
                  ' assert json.loads(subprocess.check_output([sys.executable,"data/scripts/fresh.py"])) == {"value":42}\n')
        assert call('write_file', {'path': 'backend/test_pipeline_script.py', 'content': source})['success']
        # A live grant must never open the core or the registry to file writes.
        for path in ('backend/base/program_boundary.py', 'backend/cognition/agent_pipeline.py',
                     'data/scripts/registry.yaml'):
            assert not call('write_file', {'path': path, 'content': 'bypass'})['success']
        result = call('patch_op', {'op': 'apply', 'verification_plan': [
            {'criterion_id': 'C1', 'command': shlex.quote(sys.executable) +
             ' -m pytest backend/test_pipeline_script.py'}],
             'active_verify_cmd': shlex.quote(sys.executable) + ' data/scripts/fresh.py'})
        assert result['success'] and result['activated'], result
        results.append(result)
        yield {'type': 'final', 'content': '프로그램 적용·활성·각인 완료'}

    runner = Runner()
    runner.ai = controller.runner.ai
    runner.ai._provider = None
    runner.ai.process_message_stream = execute
    controller.runner = runner
    monkeypatch.setattr('system_ai_core._switch_to_role', lambda *a: None)
    monkeypatch.setattr('final_evaluator.invoke', lambda c, *a, **kw: verdict(c))
    import execution_turn
    token = execution_turn._current.set(execution_turn.Binding(runner, 'worker', 'script-repair'))
    try:
        with tc.actor_context(agent_id='worker', task_id='script-repair', origin='user'):
            events = list(runner._cognitive_stream_body('#repair 코어 수정 없이 스크립트 수리를 완료해줘', []))
            assert not [e for e in events if e['type'] == 'error'], events
            assert red_grant.active_grant(task_id='script-repair') is None
    finally:
        execution_turn._current.reset(token)
    assert len(results) == int(owner)
    if not owner:
        assert (repo / 'data/scripts/registry.yaml').read_text() == '{}\n'
        return
    from repair_readiness import program_published
    assert program_published(repo, st.read_session(str(repo), 'script-repair'))



def test_report_read_keeps_original_source_and_candidate_code_stays_separate(repair):
    repo, wt, st, controller, call = repair
    report = repo / 'data/outputs/research/report.md'
    report.parent.mkdir(parents=True)
    report.write_text('Read the report and finish the repair.\n')
    for path in [str(report), 'data/outputs/research/report.md']:
        result = call('read_file', {'path': path})
        assert 'Read the report' in str(result), result
    assert not (wt / 'data/outputs/research/report.md').exists()
    (wt / 'backend/candidate.py').write_text('CANDIDATE = True\n')
    (repo / 'backend/candidate.py').write_text('LIVE = True\n')
    assert 'CANDIDATE' in str(call('read_file', {'path': 'backend/candidate.py'}))
    assert 'CANDIDATE' in str(call('read_file', {'path': str(repo / 'backend/candidate.py')}))
    # Deleted/missing candidate implementation cannot quietly read the live source.
    (wt / 'backend/candidate.py').unlink()
    assert 'LIVE' not in str(call('read_file', {'path': 'backend/candidate.py'}))


def test_prior_owned_candidate_is_readable_but_never_a_write_destination(repair):
    repo, wt, st, controller, call = repair
    old = repo / '.worktrees/repair-old'
    (old / 'data/scripts').mkdir(parents=True)
    (old / 'data/scripts/partial.py').write_text('PARTIAL = 42\n')
    st._save_session(str(repo), {'key': 'old', 'owner': 'owner', 'status': 'staging',
                                'worktree': '.worktrees/repair-old'})
    for path in [str(old / 'data/scripts/partial.py'), '.worktrees/repair-old/data/scripts/partial.py']:
        assert 'PARTIAL = 42' in str(call('read_file', {'path': path}))
        assert not call('write_file', {'path': path, 'content': 'changed'})['success']
    st._save_session(str(repo), {'key': 'old', 'owner': 'someone_else', 'status': 'staging',
                                'worktree': '.worktrees/repair-old'})
    assert 'PARTIAL = 42' not in str(call('read_file', {'path': str(old / 'data/scripts/partial.py')}))
    assert (old / 'data/scripts/partial.py').read_text() == 'PARTIAL = 42\n'


@pytest.mark.parametrize('relative', ['../outside.txt', '.git/config'])
def test_source_reads_cannot_open_private_state_or_escape(repair, relative):
    repo, wt, st, controller, call = repair
    from test_repair_workspace_completion import module
    with pytest.raises((ValueError, PermissionError)):
        module('repair_tool_scope').source_path(st, repo, wt, Path(relative))



def test_legacy_manual_registry_is_preserved_then_only_official_entry_is_registered(repair):
    import base64
    import yaml
    repo, wt, st, controller, call = repair
    (wt / 'data/scripts/fresh.py').write_text('import json\nprint(json.dumps({"value":42}))\n')
    path = wt / 'data/scripts/registry.yaml'
    draft = 'unapproved: {file: imaginary.py}\n'
    path.write_text(draft)
    result = call('script_op', {'op': 'register', 'id': 'fresh', 'path': 'data/scripts/fresh.py'})
    assert result['success'] and result['recovered_draft'], result
    assert set(yaml.safe_load(path.read_text())) == {'fresh'}
    assert (repo / 'data/scripts/registry.yaml').read_text() == '{}\n'
    session = st.read_session(str(repo), 'script-repair')
    assert base64.b64decode(session['managed_drafts'][0]['data']).decode() == draft
    st._candidate.collect(str(repo), session)


def test_failed_legacy_registration_keeps_exact_draft(repair):
    repo, wt, st, controller, call = repair
    path = wt / 'data/scripts/registry.yaml'
    draft = 'unapproved: {file: imaginary.py}\n'
    path.write_text(draft)
    result = call('script_op', {'op': 'register', 'id': 'missing', 'path': 'data/scripts/missing.py'})
    assert not result['success']
    assert path.read_text() == draft
    assert not st.read_session(str(repo), 'script-repair').get('managed_files')



def test_restartable_host_edit_reaches_deferred_apply_after_real_candidate_check(repair, monkeypatch):
    import program_boundary
    repo, wt, st, controller, call = repair
    monkeypatch.setitem(program_boundary.RESTART_MODULES, 'host_lifetime', 'process lifetime')
    relative = 'backend/host_lifetime.py'
    result = call('write_file', {'path': relative, 'content': 'VALUE = 42\n'})
    assert result['success'], result
    test = 'import runpy\ndef test_value(): assert runpy.run_path("backend/host_lifetime.py")["VALUE"] == 42\n'
    assert call('write_file', {'path': 'backend/test_host_lifetime.py', 'content': test})['success']
    scheduled = []
    def schedule(repo, session, checks, verify, active):
        assert session['readiness']['decision']['status'] == 'APPROVED'
        assert session['sealed'][relative]['after']
        scheduled.append(session['key'])
        return {'success': True, 'scheduled': True, 'worktree': session['worktree']}
    monkeypatch.setattr(st, '_schedule_deferred_apply', schedule)
    result = call('patch_op', {'op': 'apply', 'verification_plan': [
        {'criterion_id': 'C1', 'command': shlex.quote(sys.executable) +
         ' -m pytest backend/test_host_lifetime.py'}]})
    assert result['success'] and result['scheduled'], json.dumps(result, ensure_ascii=False)
    assert scheduled == ['script-repair']
    assert not (repo / relative).exists()



def test_runtime_diagnostics_can_be_read_without_opening_state_writes(repair):
    repo, wt, st, controller, call = repair
    state = repo / 'data/restart_control/state.json'
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text('{"phase":"ACTIVE"}')
    for name in (str(state), 'data/restart_control/state.json', '~workspace/data/restart_control/state.json'):
        assert 'ACTIVE' in call('read_file', {'path': name})
        assert not call('write_file', {'path': name, 'content': '{"phase":"forged"}'})['success']
    assert state.read_text() == '{"phase":"ACTIVE"}'
    assert not (wt / 'data/restart_control/state.json').exists()

if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))


def test_host_indexes_new_candidate_for_builders_without_changing_canonical_index(repair):
    repo, wt, st, controller, call = repair
    index = (repo / '.git/index').read_bytes()
    result = call('write_file', {'path': 'data/scripts/new_build_input.py', 'content': 'VALUE = 1\n'})
    assert result['success'], result
    session = st.read_session(str(repo), 'script-repair')
    st._candidate.collect(str(repo), session)
    command = ['git', 'ls-files', '--', 'data/scripts/new_build_input.py']
    assert subprocess.check_output(command, cwd=wt, text=True).strip() == 'data/scripts/new_build_input.py'
    assert not subprocess.check_output(command, cwd=repo, text=True).strip()
    assert (repo / '.git/index').read_bytes() == index
    # Existing tests are maintained in the candidate, without touching the live index.
    (wt / 'backend/test_existing.py').write_text('def test_existing(): pass\n')
    st._candidate.collect(str(repo), session)
    assert any(row['rel'] == 'backend/test_existing.py' for row in session['files'].values())
    assert (repo / '.git/index').read_bytes() == index


@pytest.fixture
def chat_turn(live_turn):
    return live_turn


def test_session_bound_repair_turn_writes_program_files_into_its_candidate(repair, chat_turn):
    """에피소드 6334: 대화 세션에 묶인 수리 턴의 평문 쓰기·편집·복사·이동·삭제가 사본에 착지한다."""
    repo, wt, st, controller, call = repair
    made = call('write_file', {'path': 'backend/new_module.py', 'content': 'VALUE = 1\n'})
    assert made['success'] and made['staged'], made
    assert (wt / 'backend/new_module.py').read_text() == 'VALUE = 1\n'
    # 실행자가 사본의 절대 경로를 그대로 준 꼴(6334 의 첫 거절).
    edit = json.loads(call('edit_file', {'path': str(wt / 'backend/cognition/victim.py'),
                                         'old_string': 'original', 'new_string': 'repaired'}))
    assert edit['success'] and edit['staged'], edit
    assert (wt / 'backend/cognition/victim.py').read_text() == "VALUE = 'repaired'\n"
    copied = call('copy_path', {'src': 'backend/new_module.py', 'dest': 'backend/copied.py'})
    assert copied['success'], copied
    moved = call('move_path', {'src': 'backend/copied.py', 'dest': 'backend/moved.py'})
    assert moved['success'], moved
    assert (wt / 'backend/moved.py').read_text() == 'VALUE = 1\n' and not (wt / 'backend/copied.py').exists()
    removed = call('delete_path', {'path': 'backend/moved.py'})
    assert removed['success'] and not (wt / 'backend/moved.py').exists(), removed
    # 정본은 적용 전까지 그대로다.
    assert (repo / 'backend/cognition/victim.py').read_text() == "VALUE = 'original'\n"
    assert not (repo / 'backend/new_module.py').exists()


def test_session_bound_repair_turn_keeps_protected_core_and_other_candidates_closed(repair, chat_turn, tmp_path):
    """수리 사본으로 여는 문은 현재 사본의 일반 프로그램만 연다."""
    import file_changes
    repo, wt, st, controller, call = repair
    # 보호 코어는 사본 안에서도 거절한다.
    with pytest.raises(PermissionError):
        file_changes.write_text(wt / 'AGENTS.md', 'FORGED')
    assert not (wt / 'AGENTS.md').exists()
    # 다른 수리 사본은 이 턴의 것이 아니다 — 거절 문구가 판정한 경로와 현재 사본을 말한다.
    other = repo / '.worktrees/repair-other/backend'
    other.mkdir(parents=True)
    with pytest.raises(PermissionError) as refused:
        file_changes.write_text(other / 'x.py', 'VALUE = 1\n')
    assert '.worktrees/repair-other/backend/x.py' in str(refused.value)
    assert wt.relative_to(repo).as_posix() in str(refused.value)
    assert not (other / 'x.py').exists()
    # 수리 턴이 아니면 사본 안이라도 열리지 않는다.
    from thread_context import repair_workspace_scope
    with repair_workspace_scope(None), pytest.raises(PermissionError):
        file_changes.write_text(wt / 'backend/late.py', 'VALUE = 1\n')
    assert not (wt / 'backend/late.py').exists()


@pytest.mark.parametrize('bound', [False, True])
def test_repair_turn_patch_edit_lands_in_candidate(repair, request, bound):
    """패치 꼴 편집도 같은 문이다 — 사본을 일반 공간으로 열어 거절하지 않는다."""
    if bound:
        request.getfixturevalue('chat_turn')
    repo, wt, st, controller, call = repair
    result = json.loads(call('edit_file', {'patch': (
        "*** Begin Patch\n*** Update File: backend/cognition/victim.py\n@@\n-VALUE = 'original'\n+VALUE = 'patched'\n"
        "*** Add File: backend/added.py\n+VALUE = 2\n*** End Patch")}))
    assert result['success'] and result['effect_scope'] == 'candidate' and result['staged'], result
    assert (wt / 'backend/cognition/victim.py').read_text() == "VALUE = 'patched'\n"
    assert (wt / 'backend/added.py').read_text() == 'VALUE = 2\n'
    assert (repo / 'backend/cognition/victim.py').read_text() == "VALUE = 'original'\n"
    assert not (repo / 'backend/added.py').exists()


def test_rewind_restores_live_files_and_leaves_the_candidate_to_its_repair(repair, tmp_path, monkeypatch):
    """수리 턴이 낀 대화의 되돌리기: 정본의 추적 변경은 복구하고 사본의 변경은 수리 절차에 남긴다."""
    import conversation_db
    import conversation_rewind as rewind
    import conversation_sessions as sessions
    monkeypatch.setattr(conversation_db, '_ckpt_schedule', None)
    monkeypatch.setattr(conversation_db, '_ckpt_apply', None)
    repo, wt, st, controller, call = repair
    db = conversation_db.ConversationDB(str(tmp_path / 'chat.db'))
    user, agent = db.get_or_create_agent('user', 'human'), db.get_or_create_agent('agent')
    store = sessions.SessionStore(db.db_path, 'messages', sessions.pair_owner(user, agent))
    sid = store.create()['id']
    binding = store.begin(sid)
    with sessions.scope(binding), sessions.effect_scope(binding):
        db.save_message(user, agent, 'repair it')
        assert call('write_file', {'path': 'backend/new_module.py', 'content': 'VALUE = 1\n'})['staged']
        assert call('write_file', {'path': 'data/guides/report.md', 'content': 'NEW GUIDE'})['success']
        db.save_message(agent, user, 'done')
    store.finish(binding)
    assert (repo / 'data/guides/report.md').read_text() == 'NEW GUIDE'
    # 반영·폐기로 사본의 파일이 사라진 뒤에도 나머지 복구가 충돌로 막히지 않는다.
    (wt / 'backend/new_module.py').unlink()
    plan = rewind.preview(store, sid, rewind.list_checkpoints(store, sid)['items'][0]['id'])
    assert not plan['conflicts'], plan
    assert [f['path'] for f in plan['files']] == [str(repo / 'data/guides/report.md')]
    assert plan['candidate_files'] == [str(wt / 'backend/new_module.py')]
    assert '수리 사본' in plan['external_effects']
    assert rewind.execute(store, sid, plan['id'])['state'] == 'completed'
    assert (repo / 'data/guides/report.md').read_text() == 'OLD GUIDE'
