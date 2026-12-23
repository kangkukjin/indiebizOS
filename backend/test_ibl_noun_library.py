"""명사의 성장 — 저장·예·개정·답의 차이·이름 바꾸기 (설계서 §6)."""
import pytest

import boot_paths  # noqa: F401
import function_store
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime
from ibl_v2_store import action, definitions, describe

READ = '''[noun:열람]($자료:"논문"=null) {
  return [{자료:thing("논문","a"),날짜:"2026-12-01"},{자료:thing("논문","b"),날짜:"2026-12-20"}] }'''
FRESH = '''[noun:신작]($일수=30):{examples:[
  {세계:{열람:{rows:[{자료:thing("논문","새"),날짜:"2026-12-21"},{자료:thing("논문","헌"),날짜:"2020-01-01"}]}}, 포함:["새"], 제외:["헌"]}
]} { return ([noun:열람]{} >> [table:filter]{where:($r)=>$r.날짜 >= date_add("2026-12-22", 0-$일수)}).자료 }'''


@pytest.fixture
def save(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(function_store, '_root_provider', lambda for_write=False: tmp_path / 'workflows')
    (tmp_path / 'workflows').mkdir()
    import workflow_store
    monkeypatch.setattr(workflow_store, '_get_workflows_path', lambda: tmp_path / 'workflows')
    return lambda code, **params: action('save', {'code': code, **params}, '.')


def ask(code):
    plan = compile_program(code, load_registry(), definitions=definitions())
    if plan.issues:
        return plan.issues[0]['code']
    return sorted(t['id'] for t in Runtime(plan).run()['value']['items'])


def test_a_saved_noun_is_there_in_the_next_program(save):
    assert save(READ)['name'] == 'noun:열람'
    out = save(FRESH)
    assert out['success'] and out['examples'] == 1
    assert ask('return [noun:신작]{}') == ['a', 'b'] and 'callable_contract' in describe('noun:신작')


def test_a_noun_that_breaks_its_own_example_is_not_saved(save):
    save(READ)
    out = save(FRESH.replace('제외:["헌"]', '제외:["새"]'))
    assert not out['success'] and '없어야 하는데 있음: 새' in out['error']
    assert 'noun:신작' not in definitions()


def test_an_example_may_not_read_the_real_world(save):
    code = '''[noun:글]($자료:"논문"=null):{examples:[{포함:["x"]}]} {
      return map([sense:sqlite]{op:"query",path:"x.db",query:"select 1"}.items,($r)=>{자료:thing("논문","x")}) }'''
    out = save(code)
    assert not out['success'] and 'sense:sqlite' in out['error'] and 'rows' in out['error']


def test_a_revision_shows_what_changes_first_and_names_what_leans_on_it(save):
    save(READ), save(FRESH)
    save('[noun:신작수]() { return [noun:신작]{} }')
    week = FRESH.replace('$일수=30', '$일수=7')
    seen = save(week, dry_run=True)
    assert seen['dry_run'] and (seen['change']['before'], seen['change']['after']) == (2, 1)
    assert [r['id'] for r in seen['change']['removed']] == ['a'] and seen['used_by'] == ['noun:신작수']
    assert ask('return [noun:신작]{}') == ['a', 'b']          # 보여 주기만 했다
    assert save(week)['success'] and ask('return [noun:신작수]{}') == ['b']


def test_dropping_an_example_that_would_fail_needs_a_reason(save):
    save(READ), save(FRESH)
    other = '[noun:신작]($일수=30) { return [noun:열람]{}.자료 }'
    assert '지난 예' in save(other)['error']
    assert save(other, reason='오래된 글도 신작으로 본다')['broken_examples']


def test_changing_a_noun_reruns_the_examples_of_those_that_lean_on_it(save):
    save(READ), save(FRESH)
    save('''[noun:최근글]():{examples:[{세계:{열람:{rows:[{자료:thing("논문","k"),날짜:"2026-12-05"}]}}, 포함:["k"]}]} { return [noun:신작]{} }''')
    out = save(FRESH.replace('$일수=30', '$일수=7'))
    assert not out['success'] and 'noun:최근글' in out['error']


def test_an_old_name_still_leads_to_the_renamed_noun(save):
    save(READ), save(FRESH)
    out = save(FRESH.replace('noun:신작', 'noun:최근자료'), workflow_id='noun:신작')
    assert out['success'] and out['renamed_from'] == 'noun:신작'
    assert ask('return [noun:신작]{}') == ask('return [noun:최근자료]{}') == ['a', 'b']
    assert 'noun:신작' not in definitions()


def test_a_project_noun_answers_only_where_it_was_made(save, monkeypatch):
    import noun_catalog
    import thread_context
    save(READ), save(FRESH)
    save('[noun:신작수]() { return [noun:신작]{} }')                      # 개인 정의는 개인 명사를 읽는다
    monkeypatch.setattr(thread_context, 'get_current_project_id', lambda: '연구')
    week = FRESH.replace('$일수=30', '$일수=7')
    out = save(week, scope='project')
    assert out['success'] and out['name'] == 'noun:신작@연구', out
    assert ask('return [noun:신작]{}') == ['b'] and ask('return [noun:신작수]{}') == ['a', 'b']
    shown = noun_catalog.nouns_map(None)
    assert '가림' in shown and shown.count('신작(') == 1
    assert describe('noun:신작')['callable_contract']['default_expressions']['일수'] == '7'
    monkeypatch.setattr(thread_context, 'get_current_project_id', lambda: None)
    assert ask('return [noun:신작]{}') == ['a', 'b'] and '가림' not in noun_catalog.nouns_map(None)


def test_a_revision_keeps_the_scope_it_was_found_in(save, monkeypatch):
    import thread_context
    save(READ), save(FRESH)
    assert not save(FRESH, scope='project')['success']                 # 프로젝트 밖
    monkeypatch.setattr(thread_context, 'get_current_project_id', lambda: '연구')
    save(FRESH, scope='project')
    out = save(FRESH.replace('$일수=30', '$일수=7'), reason='주간')
    assert out['name'] == 'noun:신작@연구'
    assert save(FRESH.replace('$일수=30', '$일수=365'), scope='personal')['name'] == 'noun:신작'
    assert ask('return [noun:신작]{}') == ['b']


def test_a_missing_noun_is_named_as_a_noun(save):
    save(READ)
    assert '비슷한 명사: 열람' in describe('noun:열람표')['error']


def test_saving_over_a_retired_name_brings_it_back(save):
    """성공이라고 답하고 부를 수 없는 채로 남기지 않는다. 다시 쓰는 까닭은 적어야 한다."""
    from ibl_v2_store import library
    import function_library
    save(READ), save(FRESH)
    row = function_store.resolve('noun:신작')
    function_library.retire('noun:신작', expected_revision=row['revision'])
    assert 'noun:신작' not in library()
    week = FRESH.replace('$일수=30', '$일수=7')
    assert not save(week)['success'] and 'noun:신작' not in library()
    assert save(week, reason='다시 쓴다')['success'] and ask('return [noun:신작]{}') == ['b']
