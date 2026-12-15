"""코퍼스의 중복 원문을 한 번 검사해도 행별 진단과 다음 검사 신선도는 보존한다."""
from pathlib import Path

import pytest


def test_build_index_isolated_by_consumer_root_and_build(tmp_path, monkeypatch):
    import json
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import iblbuild_derive as derive

    def write(root, value):
        path = root / 'data/packages/installed/tools/probe/tool.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'tools': [{'name': 'probe', 'params': {'value': value}}]}))
        return path

    path = write(tmp_path, 1)
    other = tmp_path / 'other'
    write(other, 2)
    original = derive._build_tool_index
    loads = []

    def build(root):
        loads.append(root)
        return original(root)

    monkeypatch.setattr(derive, '_build_tool_index', build)
    with derive.tool_index_session():
        first = derive.build_tool_index(tmp_path)
        first['probe'][1]['params']['value'] = 99
        assert derive.build_tool_index(tmp_path)['probe'][1]['params']['value'] == 1
        assert derive.build_tool_index(other)['probe'][1]['params']['value'] == 2
    assert len(loads) == 2
    write(tmp_path, 3)
    with pytest.raises(RuntimeError), derive.tool_index_session():
        assert derive.build_tool_index(tmp_path)['probe'][1]['params']['value'] == 3
        raise RuntimeError('interrupted build')
    assert derive._tool_indexes.get() is None
    path.unlink()
    assert derive.build_tool_index(tmp_path) == {}


def test_template_duplicates_preserve_locations_and_next_pass_freshness(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import iblbuild_appview as gate
    import ibl_v2_adapters as adapters
    import ibl_v2_compile as compiler
    import ibl_v2_store as store

    def adapter(kind):
        return adapters.Adapter({'version': 1, 'params': {'value': kind},
                                 'result': 'Number', 'effects': ['pure']}, lambda *a: 1)

    registry = {'probe:read': adapter('Number')}
    import vocabulary_state as vs
    from ibl_dependencies import _check_value
    scans, checks = [], []
    location = vs._location_root
    monkeypatch.setattr(vs, '_location_root', lambda root, kind: scans.append(kind) or location(root, kind))
    monkeypatch.setattr(vs, '_SCOPE_WINDOW_S', 0.0)
    calls = []
    compile_program = compiler.compile_program

    def compile_source(source, *args, **kwargs):
        calls.append(source)
        vs.inventory(tmp_path)
        _check_value(('test', 'templates'), lambda: checks.append(1) or True)
        return compile_program(source, *args, **kwargs)

    good = '[probe:read]{value:1}'
    bad = '[probe:read]{value:"x"}'
    rows = [('a', {'action': good}), ('b', {'action': good}),
            ('c', {'action': bad}), ('d', {'action': bad})]
    monkeypatch.setattr(gate, '_edition2_blocks', lambda _: rows)
    monkeypatch.setattr(adapters, 'load_registry', lambda *a: registry.copy())
    monkeypatch.setattr(store, 'definitions', lambda: {})
    monkeypatch.setattr(compiler, 'compile_program', compile_source)
    errors, warnings = gate.check_app_templates_edition2({}, Path('.'))
    assert calls == [good, bad] and warnings == []
    assert len(errors) == 2 and errors[0].startswith('c:') and errors[1].startswith('d:')
    registry['probe:read'] = adapter('Text')
    errors, warnings = gate.check_app_templates_edition2({}, Path('.'))
    assert calls == [good, bad, good, bad] and warnings == []
    assert scans == ['installed', 'installed'] and checks == [1, 1]
    assert len(errors) == 2 and errors[0].startswith('a:') and errors[1].startswith('b:')


def test_phone_reachability_reads_verified_packages_once_per_pass(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import iblbuild_derive as derive
    import iblbuild_validators as gate

    scans = []
    monkeypatch.setattr(derive, 'verified_phone_packages', lambda root: scans.append(root) or set())
    monkeypatch.setattr(gate, 'build_tool_index', lambda root: {'tool': (root,)})
    actions = {name: {'tool': 'tool', 'runs_on': 'anywhere'} for name in ('one', 'two')}
    for n in (1, 2):
        errors = gate.validate_phone_reachability({'nodes': {'sense': {'actions': actions}}}, tmp_path)
        assert len(errors) == 2 and scans == [tmp_path] * n


def test_calendar_check_still_finds_both_kinds_of_write(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import iblbuild_schedule_rules as gate

    folder = tmp_path / 'backend'
    folder.mkdir()
    (folder / 'a.py').write_text('def change(c): c.config["events"].append({})')
    (folder / 'b.py').write_text('async def save(c): c._save_config()')
    (folder / 'c.py').write_text('def other(): return 42')
    errors = gate.validate_calendar_write_path(tmp_path)
    assert len(errors) == 2 and 'a.py' in errors[0] and 'b.py' in errors[1]


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
