"""정의를 다른 몸으로 (설계서 §8)."""
import pytest

import boot_paths  # noqa: F401
import function_store
from ibl_v2_store import action, definitions
from test_ibl_noun_library import FRESH, READ
from workflow_engine import execute_workflow_action

HELP = '[def:며칠전]($일수){ return date_add("2026-12-22", 0-$일수) }'
LEANS = FRESH.replace('date_add("2026-12-22", 0-$일수)', '[fn:며칠전]{일수:$일수}')


@pytest.fixture
def body(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path / 'state'))
    import workflow_store

    def move(name):
        root = tmp_path / name
        root.mkdir(exist_ok=True)
        monkeypatch.setattr(function_store, '_root_provider', lambda for_write=False: root)
        monkeypatch.setattr(workflow_store, '_get_workflows_path', lambda: root)
    move('여기')
    return move


def sent():
    for code in (HELP, READ, LEANS):
        assert action('save', {'code': code}, '.')['success']
    return execute_workflow_action('detail', {'workflow_id': 'noun:신작'}, '.')['bundle']


def test_a_noun_travels_with_everything_it_leans_on(body):
    bundle = sent()
    assert bundle[-1]['name'] == 'noun:신작' and {b['name'] for b in bundle} == {'며칠전', 'noun:열람', 'noun:신작'}
    body('저기')
    assert 'noun:신작' not in definitions()
    seen = action('save', {'bundle': bundle, 'dry_run': True}, '.')
    assert seen['would_save'] == [b['name'] for b in bundle] and 'noun:신작' not in definitions()
    out = action('save', {'bundle': bundle}, '.')
    assert out['success'] and out['saved'] == [b['name'] for b in bundle] and 'noun:신작' in definitions()
    assert action('save', {'bundle': bundle}, '.')['already_here'] == [b['name'] for b in bundle]


def test_nothing_is_saved_when_a_name_means_something_else_here(body):
    bundle = sent()
    body('저기')
    action('save', {'code': READ.replace('"b"', '"다른것"')}, '.')
    out = action('save', {'bundle': bundle}, '.')
    assert not out['success'] and 'noun:열람' in out['error'] and 'noun:신작' not in definitions()


def test_nothing_is_saved_when_it_does_not_hold_here(body):
    bundle = [b for b in sent() if b['name'] != '며칠전']
    body('저기')
    out = action('save', {'bundle': bundle}, '.')
    assert not out['success'] and '아무것도 저장하지 않았습니다' in out['error'] and 'noun:열람' not in definitions()
