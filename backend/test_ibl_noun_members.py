"""회원의 명사는 회원의 폴더에 — 주인과 같은 장치, 다른 저장소."""
import pytest

import boot_paths  # noqa: F401
import function_store
import noun_observations
import principal
from ibl_v2_store import action, definitions

SOURCE = '[noun:%s]($자료:"논문"=null):{examples:[{포함:["a"]}]} { return [{자료:thing("논문","a")}] }'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_BASE_PATH', str(tmp_path))
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path / 'data'))
    return tmp_path


def member(name, home):
    from contextlib import ExitStack
    import member_runtime
    stack = ExitStack()
    stack.enter_context(principal.narrow(principal.Principal(kind=principal.KIND_MEMBER, id=name, device_id='d-' + name), 'test'))
    stack.enter_context(member_runtime.turn_scope(home / ('turn-' + name), 'd-' + name, 't', None, {}))
    return stack


def test_a_member_saves_into_their_own_ledger(home):
    assert action('save', {'code': SOURCE % '주인것'}, '.')['success']
    with member('가', home):
        saved = action('save', {'code': SOURCE % '회원것'}, '.')
        assert saved['success'], saved
        assert 'noun:회원것' in definitions() and 'noun:주인것' not in definitions()
        assert str(function_store.storage_root()).startswith(str(home / 'data' / 'member_home'))
    with member('나', home):
        assert not [k for k in definitions() if k.startswith('noun:')]
    assert 'noun:회원것' not in definitions() and 'noun:주인것' in definitions()


def test_a_member_may_not_look_into_the_owners_ledger(home):
    from workflow_engine import execute_workflow_action
    assert action('save', {'code': SOURCE % '주인것'}, '.')['success']
    with member('가', home):
        listed = execute_workflow_action('workflow', {'op': 'list'}, '.')
        assert listed['count'] == 0
        assert not execute_workflow_action('workflow', {'op': 'detail', 'name': 'noun:주인것'}, '.').get('code')
        execute_workflow_action('workflow', {'op': 'delete', 'name': 'noun:주인것'}, '.')
    assert 'noun:주인것' in definitions()


def test_observations_stay_with_the_person_who_saw_them(home):
    row = {'논문': {'kind': '논문', 'id': 'x', 'label': 'x'}}
    noun_observations.record('저작', ['논문'], [row], action='sense:paper')
    with member('가', home):
        assert not noun_observations.known('저작')
        noun_observations.record('저작', ['논문'], [{'논문': {'kind': '논문', 'id': 'y', 'label': 'y'}}], action='sense:paper')
        assert noun_observations.path().is_relative_to(home / 'data' / 'member_home')
    assert 'y' not in str(noun_observations.known('저작'))
    with principal.narrow(principal.Principal(kind='anonymous'), 'test'):
        assert noun_observations.path() is None


def test_a_member_sees_only_the_nouns_the_owner_opened(home):
    from noun_catalog import entries
    assert action('save', {'code': SOURCE % '바탕'}, '.')['success']
    lean = '[noun:얹음]($자료:"논문"=null) { return [noun:바탕]{자료:$자료} }'
    refused = action('save', {'code': lean, 'members': True}, '.')
    assert not refused['success'] and 'noun:바탕' in refused['error']      # 기대는 것이 닫혀 있으면 열어도 못 쓴다
    assert action('save', {'code': SOURCE % '바탕', 'members': True}, '.')['success']
    assert action('save', {'code': lean, 'members': True, 'description': '열어 준 것'}, '.')['success']
    assert action('save', {'code': SOURCE % '닫힌것'}, '.')['success']
    with member('가', home):
        assert {k for k in definitions() if k.startswith('noun:')} == {'noun:바탕', 'noun:얹음'}
        assert {r['name']: r['note'] for r in entries()}['얹음'] == '열어 준 것'
        mine = (SOURCE % '바탕').replace('["a"]', '["b"]').replace('"논문","a"', '"논문","b"')
        assert action('save', {'code': mine}, '.')['success'] and definitions()['noun:바탕'] == mine
    assert definitions()['noun:바탕'] == SOURCE % '바탕'                     # 회원의 개정은 회원의 것이다
    assert action('save', {'code': SOURCE % '얹음', 'members': False}, '.')['success']
    with member('나', home):
        assert {k for k in definitions() if k.startswith('noun:')} == {'noun:바탕'}


def test_opening_survives_a_later_revision_and_an_update_of_the_body(home, tmp_path):
    import function_install
    from function_library import opened
    assert action('save', {'code': SOURCE % '바탕', 'members': True}, '.')['success']
    assert action('save', {'code': (SOURCE % '바탕').replace('return [', 'return  [')}, '.')['success']
    assert 'noun:바탕' in opened()
    assert action('save', {'code': SOURCE % '닫힌것'}, '.')['success']
    leaning = '[noun:바탕]($자료:"논문"=null) { return [noun:닫힌것]{자료:$자료} }'
    refused = action('save', {'code': leaning}, '.')              # 열린 것이 닫힌 것에 기대게 고칠 수 없다
    assert not refused['success'] and 'noun:닫힌것' in refused['error']
    folder = home / 'data' / 'idioms'
    folder.mkdir(parents=True)
    (folder / 'installed.json').write_text('{"noun:동봉":"a.ibl"}', encoding='utf-8')
    (folder / 'a.ibl').write_text(SOURCE % '동봉', encoding='utf-8')
    function_install.install(home)
    row = action('save', {'code': SOURCE % '동봉', 'members': True}, '.')
    assert row['success'] and 'noun:동봉' in opened()
    (folder / 'a.ibl').write_text((SOURCE % '동봉').replace('return [', 'return   ['), encoding='utf-8')
    assert function_install.install(home)['updated'] == ['noun:동봉']
    assert 'noun:동봉' in opened()
