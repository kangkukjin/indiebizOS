"""Registry publication rechecks callers that arrived after candidate preparation."""
import base64

import boot_paths  # noqa: F401
import pytest
import yaml
from script_mutation import activation_scope
from test_capability_changes import body, register  # noqa: F401


def test_new_live_caller_prevents_prepared_contract_break(body):
    root, ops = body
    path = root / 'data/scripts/sample.py'
    path.write_text('print("{}")')
    contract = {'version': 1, 'params': {'x': 'Number'}, 'required': ['x'], 'result': 'Record',
                'effects': ['pure'], 'adapter': {'protocol': 'registered-json/1'}}
    assert ops.op_register({'id': 'sample', 'path': str(path), 'callable_contract': contract})['success']
    registry = root / 'data/scripts/registry.yaml'
    before = registry.read_bytes()
    broken = {**contract, 'params': {'y': 'Number'}, 'required': ['y']}
    # Staging passes with no consumers. A consumer appears before live apply.
    assert ops.op_register({'id': 'sample', 'path': str(path), 'callable_contract': broken})['success']
    after = registry.read_bytes()
    registry.write_bytes(before)
    register('new_caller', '[def:new_caller](){return [self:script]{id:"sample",args:{x:1}}}')
    session = {'sealed': {'data/scripts/registry.yaml': {
        'before_data': base64.b64encode(before).decode(), 'data': base64.b64encode(after).decode()}}}
    with pytest.raises(ValueError, match='호출자'):
        with activation_scope(root, session):
            pytest.fail('an incompatible registry must not reach apply')
    assert registry.read_bytes() == before
    # Changing only metadata keeps the existing consumer contract intact.
    compatible = yaml.safe_load(before)
    compatible['sample']['description'] = 'revised'
    session['sealed']['data/scripts/registry.yaml']['data'] = base64.b64encode(
        yaml.safe_dump(compatible).encode()).decode()
    with activation_scope(root, session):
        assert registry.read_bytes() == before


@pytest.mark.parametrize('change', ['remove', 'redirect', 'metadata'])
def test_scoped_publication_cannot_change_another_script(body, change):
    root, _ = body
    before = {'owned': {'file': 'owned.py'}, 'other': {'file': 'other.py'}}
    after = {k: dict(v) for k, v in before.items()}
    if change == 'remove':
        after.pop('other')
    elif change == 'redirect':
        after['other']['file'] = 'owned.py'
    else:
        after['other']['description'] = 'out of scope'
    session = {'task_scope': {'paths': ['data/scripts/owned.py']},
               'sealed': {'data/scripts/registry.yaml': {
                   'before_data': base64.b64encode(yaml.safe_dump(before).encode()).decode(),
                   'data': base64.b64encode(yaml.safe_dump(after).encode()).decode()}}}
    with pytest.raises(PermissionError, match='범위 밖'):
        with activation_scope(root, session):
            pytest.fail('shared registry may not expand the scoped repair')


def test_local_registration_can_change_without_touching_shared_registry(body):
    root, ops = body
    scripts = root / 'data/scripts'
    shared = scripts / 'registry.yaml'
    original = shared.read_bytes() if shared.exists() else None
    private = scripts / 'personal'
    private.mkdir()
    (private / '.origin').write_text('user')
    source = private / 'entry.py'
    source.write_text('print("{}")')
    args = {'id': 'private_example', 'path': str(source)}
    assert ops.op_register(args)['success']
    assert ops.op_register({**args, 'description': 'updated'})['success']
    assert ops._read_registry()['private_example']['description'] == 'updated'
    assert ops.op_remove({'id': 'private_example'})['success']
    assert 'private_example' not in ops._read_registry()
    assert (shared.read_bytes() if shared.exists() else None) == original


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
