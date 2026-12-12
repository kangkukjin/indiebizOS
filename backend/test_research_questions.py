"""질문 계약의 인용·동시 수정·재개·격리 회귀. 외부 모델 호출 없음."""
import boot_paths  # noqa: F401
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from research_store import ResearchStore, ResearchConflict
from research_library import ResearchLibrary
from research_questions import ResearchQuestions
from research_context import scope


@pytest.fixture
def world(tmp_path):
    store = ResearchStore(tmp_path, 'question-test')
    tid = store.create_thread('연구')['id']
    return store, tid, ResearchQuestions(store, tid)


def create(questions, **changes):
    return questions.apply([{'expected_revision': 0, 'text': '어떤 조건에서 효과가 있는가?', **changes}])['items'][0]


def update(questions, q, **changes):
    return questions.apply([{'question_id': q['question_id'], 'expected_revision': q['revision'], **changes}])['items'][0]


def reference(store, tid, content='관찰된 효과가 있다.'):
    receipt = ResearchLibrary(store, tid).capture(content, title='자료', paragraphs=[('p1', content)])
    return {'version_ref': receipt['version_ref'], 'extraction_revision': 1, 'locator': 'p1', 'quote': content}


def test_revision_cas_atomic_batch_and_history(world):
    store, tid, questions = world
    q = create(questions)
    with pytest.raises(ResearchConflict):
        questions.apply([{'expected_revision': 0, 'text': '롤백돼야 한다'},
                         {'question_id': q['question_id'], 'expected_revision': 0, 'text': '충돌'}])
    assert len(questions.read()['items']) == 1
    def attempt(i):
        try:
            return update(questions, q, provisional_answer=str(i))
        except ResearchConflict:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(r is not None for r in pool.map(attempt, range(4))) == 1
    reopened = ResearchQuestions(ResearchStore(store.path), tid)
    history = reopened.read(question_id=q['question_id'], history=True)['items']
    assert [r['revision'] for r in history] == [2, 1]
    assert history[0]['previous_revision_digest'] == history[1]['revision_digest']
    assert history[1]['provisional_answer'] == ''
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM research_events WHERE kind LIKE 'question.%'").fetchone()[0] == 2


def test_reference_exact_quote_extraction_and_thread_scope(world):
    store, tid, questions = world
    ref = reference(store, tid)
    q = create(questions, supporting=[ref])
    assert q['supporting'][0]['observed_in'] == []
    for changed in ({'quote': '없는 원문'}, {'locator': 'p2'}, {'extraction_revision': 2}):
        with pytest.raises(ValueError):
            update(questions, q, supporting=[{**ref, **changed}])
    other = store.create_thread('독립')['id']
    with pytest.raises(ValueError):
        create(ResearchQuestions(store, other), supporting=[ref])
    assert not ResearchQuestions(store, other).read()['items']
    with pytest.raises(ValueError):
        ResearchQuestions(store, other).apply([{'question_id': q['question_id'], 'expected_revision': 0, 'text': '침범'}])


def test_agent_new_reference_requires_read_and_receipts_cannot_be_forged(world):
    store, tid, questions = world
    ref = reference(store, tid)
    run, _ = store.begin_run(tid, '조사', 'first')
    change = {'expected_revision': 0, 'text': '효과?', 'supporting': [{**ref, 'observed_in': [{'run_id': run}]}]}
    with pytest.raises(ValueError, match='읽은 뒤'):
        questions.apply([change], origin='agent', run=run)
    with scope({'project_uid': store.uid, 'thread_id': tid, 'run_id': run, 'path': str(store.path), 'epoch': store.epoch, 'mode': 'research'}):
        ResearchLibrary(store, tid).read(ref['version_ref'])
    q = questions.apply([change], origin='agent', run=run)['items'][0]
    assert q['supporting'][0]['observed_in'] == [{'run_id': run}]
    store.write_response(tid, run, '완료', 'completed')
    with pytest.raises(ResearchConflict):
        questions.apply([{'question_id': q['question_id'], 'expected_revision': 1}], origin='agent', run=run)
    later, _ = store.begin_run(tid, '이어서', 'second')
    q = questions.apply([{'question_id': q['question_id'], 'expected_revision': 1, 'provisional_answer': '잠정 판단'}], origin='agent', run=later)['items'][0]
    assert q['supporting'][0]['observed_in'] == [{'run_id': run}]


def test_reference_errors_identify_failed_source_and_distinguish_recovery(world):
    store, tid, questions = world
    ref = reference(store, tid)
    run, _ = store.begin_run(tid, '오류 복구', 'reference-errors')
    change = {'expected_revision': 0, 'text': '효과?', 'supporting': [ref]}
    with pytest.raises(ValueError) as unread:
        questions.apply([change], origin='agent', run=run)
    assert ref['version_ref'] in str(unread.value)
    assert 'locator=p1' in str(unread.value) and '원문 일치는 확인' in str(unread.value)
    assert 'self:notebook read' in str(unread.value)
    with pytest.raises(ValueError) as mismatch:
        questions.apply([{**change, 'supporting': [{**ref, 'locator': 'p2'}]}], origin='agent', run=run)
    assert 'locator=p2' in str(mismatch.value) and '원문 위치와 일치하지' in str(mismatch.value)
    assert not questions.read()['items']
    with scope({'project_uid': store.uid, 'thread_id': tid, 'run_id': run}):
        ResearchLibrary(store, tid).read(ref['version_ref'], revision=ref['extraction_revision'])
    assert questions.apply([change], origin='agent', run=run)['items'][0]['supporting']


def test_resolution_is_not_truth_and_new_information_reopens(world):
    store, tid, questions = world
    ref = reference(store, tid)
    counter = reference(store, tid, '다른 조건에서는 효과가 없다.')
    q = create(questions, supporting=[ref], contradicting=[counter], provisional_answer='조건에 따라 다르다', gaps=['조건 확인'])
    resolution = {'disposition': 'answered', 'rationale': '자료를 검토함'}
    with pytest.raises(ValueError):
        update(questions, q, resolution=resolution)
    with pytest.raises(ValueError, match='반박'):
        update(questions, q, gaps=[], resolution=resolution)
    with pytest.raises(ValueError, match='verified'):
        update(questions, q, resolution={'disposition': 'verified', 'rationale': '확인'})
    q = update(questions, q, gaps=[], resolution={**resolution, 'objections': [
        {'evidence_id': q['contradicting'][0]['evidence_id'], 'rationale': '서로 다른 조건을 비교한 자료다'}]})
    assert q['status'] == 'resolved'
    q = update(questions, q, gaps=['표본 차이도 확인'])
    assert q['status'] == 'open' and q['resolution'] is None
    assert questions.read(question_id=q['question_id'], history=True)['items'][1]['resolution']


def test_context_bounded_and_identity_survives_wording(world):
    store, tid, questions = world
    q = create(questions)
    duplicate = create(questions)
    assert duplicate['duplicate_candidates'] == [q['question_id']]
    updated = update(questions, q, text='새로운 질문 표현')
    assert updated['question_id'] == q['question_id'] and updated['fingerprint'] != q['fingerprint']
    assert questions.context(budget=1)['omitted'] == 2
    from research_runner import _context, QUESTIONS_ROLE
    payload = json.loads(_context(store, store.thread(tid), '질문').split('>\n', 1)[1].rsplit('\n<', 1)[0])
    assert payload['research_questions']['total'] == 2
    assert 'provisional_answer' in payload['research_questions']['items'][0]
    assert 'expected_revision' in QUESTIONS_ROLE
    other = store.create_thread('다른 대화')['id']
    assert ResearchQuestions(store, other).context()['total'] == 0


def test_long_answer_storage_preserves_versions_without_expanding_context(world):
    _, _, questions = world
    from research_questions import ANSWER_MAX_CHARS
    original = ('조건과 반론을 보존한다. ' * 400).strip()
    q = create(questions, provisional_answer=original, gaps=['외부 검증 필요'])
    final = original + '추가 판단. ' * 200
    final = final + '가' * (ANSWER_MAX_CHARS - len(final))
    updated = update(questions, q, provisional_answer=final)
    assert len(final) == ANSWER_MAX_CHARS
    assert questions.read(question_id=q['question_id'])['items'][0]['provisional_answer'] == final
    assert questions.revision(q['question_id'], 1)['provisional_answer'] == original
    context = questions.context(question_ids=[q['question_id']])
    assert context['projection_chars'] <= context['budget']
    shown = context['items'][0]
    assert shown['provisional_answer'] == final[:600]
    assert shown['omitted_fields']['provisional_answer_chars'] == len(final) - 600
    assert shown['gaps'] == ['외부 검증 필요']
    with pytest.raises(ValueError, match=str(ANSWER_MAX_CHARS)):
        questions.apply([{'expected_revision': 0, 'text': '함께 취소될 질문'},
                         {'question_id': q['question_id'], 'expected_revision': updated['revision'],
                          'provisional_answer': final + '초과'}])
    assert len(questions.read()['items']) == 1
    assert questions.read()['items'][0]['revision'] == updated['revision']


def test_public_operations_and_context_isolation(world, monkeypatch):
    import research_threads
    store, tid, questions = world
    monkeypatch.setattr(research_threads, 'resolve', lambda ref: ({'name': '연구'}, store))
    params = {'project_ref': store.uid, 'thread_ref': tid}
    out = research_threads.project_operation({**params, 'op': 'thread_update', 'questions': [{'expected_revision': 0, 'text': '조사할 질문'}]})
    qid = out['items'][0]['question_id']
    read = research_threads.project_operation({**params, 'op': 'thread_messages', 'questions_only': True, 'question_id': qid})
    assert read['items'][0]['text'] == '조사할 질문'
    with pytest.raises(ValueError):
        research_threads.project_operation({**params, 'op': 'thread_update', 'notes': '혼합', 'questions': []})
    with scope({'thread_id': tid, 'project_uid': store.uid}):
        with pytest.raises(PermissionError):
            research_threads.project_operation({**params, 'thread_ref': store.create_thread('다른')['id'], 'op': 'thread_messages', 'questions_only': True})


def test_chain_damage_fails_closed(world):
    store, tid, questions = world
    q = create(questions)
    update(questions, q, provisional_answer='새 답')
    with store.connect(True) as db:
        db.execute('DELETE FROM research_questions WHERE question_id=? AND revision=1', (q['question_id'],))
    with pytest.raises(ResearchConflict):
        questions.read()


def test_copy_preserves_history_in_new_project_namespace(tmp_path, monkeypatch):
    import system_docs
    from project_manager import ProjectManager
    monkeypatch.setattr(system_docs, 'update_inventory_projects', lambda *a: None)
    monkeypatch.setattr(system_docs, 'log_change', lambda *a: None)
    manager = ProjectManager(tmp_path)
    row = manager.create_project('원본', project_kind='research')
    store = ResearchStore(row['path'])
    tid = store.create_thread('질문')['id']
    q = create(ResearchQuestions(store, tid), supporting=[reference(store, tid)])
    copied = manager.copy_item(row['id'], '복제')
    clone = ResearchStore(copied['path'])
    questions = ResearchQuestions(clone, tid)
    restored = questions.read()['items'][0]
    assert restored['project_ref'] != q['project_ref']
    assert restored['question_id'] == q['question_id']
    update(questions, restored, provisional_answer='복제에서만 수정')
    assert ResearchQuestions(store, tid).read()['items'][0]['revision'] == 1


def test_library_mode_allows_local_questions_but_not_settings(world):
    from research_context import before
    store, tid, _ = world
    context = {'project_uid': store.uid, 'thread_id': tid, 'mode': 'library'}
    params = {'op': 'thread_update', 'project_ref': store.uid, 'thread_ref': tid, 'questions': []}
    with scope(context):
        before({'research_local': True}, params)
        with pytest.raises(PermissionError):
            before({'research_local': True}, {**params, 'mode': 'research'})
        with pytest.raises(PermissionError):
            before({'research_local': True}, {**params, 'thread_ref': 'other'})


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))


def test_current_question_and_old_open_question_survive_recent_noise(world):
    store, tid, questions = world
    old = create(questions, text='한국 인구 감소의 원인은 무엇인가?', scope='전체 연구 목적')
    for i in range(20):
        create(questions, text=f'별도 기업 {i} 매출', provisional_answer='설명' * 300)
    context = questions.context(query='한국 인구 감소 원인을 다시 확인')
    assert context['items'][0]['question_id'] == old['question_id']
    assert context['omitted'] > 0
    explicit = questions.context(query='계속', question_ids=[old['question_id']])
    assert explicit['items'][0]['question_id'] == old['question_id']


def test_projection_keeps_omitted_revision_and_origin_after_correction(world):
    store, tid, questions = world
    q = create(questions, text='원래 요구', scope='스타일 후보 비교',
               provisional_answer='가' * 1000, gaps=['확인' + str(i) for i in range(6)])
    projection = questions.context(question_ids=[q['question_id']])
    item = projection['items'][0]
    assert item['origin'] == 'user' and item['revision_digest'] == q['revision_digest']
    assert item['omitted_fields']['provisional_answer_chars'] == 400
    assert item['omitted_fields']['gaps'] == 3
    corrected = update(questions, q, scope='기존 자료 진단이 아니라 외부 스타일 후보 비교')
    old = questions.revision(item['question_id'], item['revision'])
    assert old['scope'] == '스타일 후보 비교' and old['revision_digest'] == item['revision_digest']
    assert questions.context()['items'][0]['revision_digest'] == corrected['revision_digest']
    compact = questions.context(budget=300, question_ids=[q['question_id']])
    assert not compact['items'] and compact['omitted_refs'][0]['revision'] == corrected['revision']
    assert compact['projection_chars'] <= 300
    assert questions.context(budget=1)['unlisted'] == 1
    other = store.create_thread('다른 대화')['id']
    with pytest.raises(ResearchConflict):
        ResearchQuestions(store, other).revision(q['question_id'], 1)


def test_explicit_then_old_open_precede_lexical_noise(world):
    _, _, questions = world
    old = create(questions, text='오래된 필수 판단', scope='핵심 요구')
    for i in range(8):
        create(questions, text=f'현재 키워드 {i}')
    requested = create(questions, text='현재 사용자가 정정한 질문')
    result = questions.context(query='현재 키워드', question_ids=[requested['question_id']])
    assert [q['question_id'] for q in result['items'][:2]] == [requested['question_id'], old['question_id']]


def test_budget_stop_does_not_close_unresolved_discriminating_question(world):
    store, tid, questions = world
    q = create(questions, supporting=[reference(store, tid)], provisional_answer='두 설명이 가능하다',
               gaps=['독립 원천 확인 실패'], next_probes=['같은 발표의 재인용인지 원 발표와 비교'])
    with pytest.raises(ValueError, match='남은 확인사항'):
        update(questions, q, resolution={'disposition': 'answered', 'rationale': '시간 소진'})
    saved = questions.read(question_id=q['question_id'])['items'][0]
    assert saved['status'] == 'open' and saved['next_probes'] == q['next_probes']


def test_change_is_revision_local_and_preserves_resolution(world):
    store, tid, questions = world
    ref = reference(store, tid)
    old = create(questions, provisional_answer='첫 판단', supporting=[ref],
                 resolution={'disposition': 'withdrawn', 'rationale': '보류'})
    pin = {k: old[k] for k in ('question_id', 'revision', 'revision_digest')}
    node = {'id': 'obs', 'kind': 'observation', 'subject': '첫 시도', 'text': ref['quote'],
            'actor': '실행자', 'sources': [old['supporting'][0]['evidence_id']]}
    change = {'nodes': [node], 'links': [{'from': 'obs', 'to': {**pin, 'field': 'provisional_answer'},
                                         'verb': '재검토한다', 'scope': '이 시도의 관측 범위'}]}
    revision = update(questions, old, change=change)
    assert revision['status'] == 'resolved'
    assert revision['change']['nodes'][0]['sources'] == old['supporting']
    assert questions.context()['items'][0]['change_omitted']
    new = update(questions, revision, provisional_answer='두 번째 판단')
    assert 'change' not in new and new['status'] == 'open'
    assert questions.revision(old['question_id'], 1) == {k: v for k, v in old.items() if k != 'duplicate_candidates'}
    assert questions.revision(old['question_id'], 2)['change'] == revision['change']
    foreign = ResearchQuestions(store, store.create_thread('다른 대화')['id'])
    for invalid in (
        {**change, 'nodes': [node, node]}, {**change, 'nodes': [{**node, 'sources': [{**ref, 'quote': '잘못된 인용'}]}]},
        {**change, 'links': [{**change['links'][0], 'from': 'missing'}]},
        {**change, 'links': [{**change['links'][0], 'to': {**pin, 'field': 'gaps[1]'}}]},
        {**change, 'links': [{**change['links'][0], 'to': {**pin, 'field': 'text', 'revision_digest': '0'*64}}]},
    ):
        with pytest.raises(ValueError):
            questions.apply([{'expected_revision': 0, 'text': '롤백'}, {'question_id': new['question_id'],
                             'expected_revision': new['revision'], 'change': invalid}])
    with pytest.raises(ValueError, match='같은 대화'):
        create(foreign, change={**change, 'nodes': [{**node, 'sources': []}]})
    assert len(questions.read()['items']) == 1


def test_two_views_share_only_the_selected_revision_and_its_direct_edges(world):
    import runpy
    from pathlib import Path
    project = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'data/scripts/연구판단보기.py'))['project']
    store, tid, questions = world
    sales = reference(store, tid, '설치 상품의 누적 후기 105건·32건')
    user = reference(store, tid, '가르친다면 정보 트리 구조를 알려주겠다.')
    author = reference(store, tid, '자료 정리와 첫 자동화를 제안한다. 크몽·숨고 유사 상품 조사는 미실행.')
    first = create(questions, text='첫 매출 후보는?', provisional_answer='설치 코칭', supporting=[sales])
    pin = {k: first[k] for k in ('question_id', 'revision', 'revision_digest')}
    nodes = [{'id':'user', 'kind':'observation', 'text': user['quote'], 'subject':'교육 의향', 'actor':'사용자',
              'sources':[user]}, {'id':'proposal', 'kind':'judgment', 'field':'provisional_answer',
              'subject':'새 납품물', 'actor':'연구자', 'state':'proposed', 'sources':[author]},
             {'id':'probe', 'kind':'attempt', 'field':'next_probes[0]', 'subject':'새 수요', 'actor':'연구자',
              'state':'unknown', 'sources':[author]}]
    second = update(questions, first, provisional_answer='자료 정리와 첫 자동화 <em>제안</em>',
                    gaps=['새 수요 미확인'], next_probes=['크몽·숨고 유사 상품 조사'], change={
                        'nodes':nodes, 'links':[{'from':'user','to':'proposal','verb':'수정을 제안하게 한다',
                        'scope':'교육 의향에 대한 해석','sources':[user,author]},
                        {'from':'proposal','to':{**pin,'field':'provisional_answer'},'verb':'수정을 제안한다',
                         'scope':'판매 근거는 기존 설치 상품에 한정','sources':[sales]}]})
    history = [second, first]
    def render(q, rows):
        return project({'selected':q, 'history':rows, 'view':'html'})
    before, after = render(first, history), render(second, history)
    assert '새 납품물' not in before['html'] and '크몽' not in before['text']
    for text in [after['html'], after['text']]:
        assert all(word in text for word in ('사용자', '교육 의향', '연구자', '제안', '새 수요 미확인',
                                             '실행 여부 미확인', '크몽·숨고', '105건·32건', '판본 1 · 설치 코칭'))
    assert '<em>제안' not in after['html'] and after['selected']['revision_digest'] in after['html']
    assert len(after['links']) == 2 and len(after['sources']) == 3 and not after['missing']
    assert render(second, [second])['missing'] == [{**pin, 'field':'provisional_answer'}]
    later = update(questions, second, provisional_answer='후속 답')
    assert '이유 미기록' in render(later, [later, *history])['text']
    assert questions.context()['items'][0]['last_change_ref']['revision_digest'] == second['revision_digest']


@pytest.fixture(scope='module')
def research_registry(tmp_path_factory):
    from ibl_v2_adapters import load_registry
    registry = load_registry(str(tmp_path_factory.mktemp("research")))
    return {key: registry[key] for key in ('self:project', 'self:script')}


def test_change_contract_checks_each_link_before_writing(world, research_registry):
    from ibl_v2_compile import compile_program
    _, _, questions = world
    node = {'id': 'j', 'kind': 'judgment', 'subject': '대상', 'text': '판단'}
    link = {'from': 'j', 'to': 'j', 'verb': '한정', 'scope': '판단 범위'}
    typo = {**link, 'scpoe': link['scope']}
    del typo['scope']
    batch = [{'text': '첫 질문', 'expected_revision': 0},
             {'text': '둘째 질문', 'expected_revision': 0, 'scope': '질문 범위',
              'change': {'nodes': [node], 'links': [link, typo]}}]

    def check():
        code = '[self:project]{op:"thread_update",questions:' + json.dumps(batch, ensure_ascii=False) + '}'
        return compile_program(code, research_registry).issues

    problem, = check()
    assert problem['code'] == 'ARGUMENT_CONTRACT'
    assert 'questions[1].change.links[1].scope 필수 필드 누락' in problem['message']
    assert 'questions[1].change.links[1].scpoe 허용되지 않은 필드' in problem['message']
    with pytest.raises(ValueError) as exc:
        questions.apply(batch)
    assert str(exc.value) == problem['message']
    assert not questions.read()['items']
    typo['scope'] = typo.pop('scpoe')
    assert not check()
    assert len(questions.apply(batch)['items']) == 2


def test_change_known_fields_and_dynamic_values(research_registry):
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime
    code = ('[self:project]{op:"thread_update",questions:[{expected_revision:0,text:$title,'
            'change:{nodes:[{id:"j",kind:"judgment",subject:"대상",text:$title}],'
            'links:[{from:"j",to:"j",verb:"한정",sources:$refs}]}}]}')
    inputs = {'title': '질문', 'refs': []}
    problem, = compile_program(code, research_registry, inputs).issues
    assert 'questions[0].change.links[0].scope' in problem['message']
    assert not compile_program(code.replace('sources:', 'scope:$title,sources:'), research_registry, inputs).issues
    dynamic = '[self:project]{op:"thread_update",questions:$batch}'
    args = {'batch': [{'change': {'nodes': [], 'links': [{'from': 'x', 'to': 'y', 'verb': '한정'}]}}]}
    plan = compile_program(dynamic, research_registry, args)
    assert not plan.issues
    result = Runtime(plan, args).run()
    assert not result['success'] and 'questions[0].change.links[0].scope' in result['error']
    assert not compile_program('[self:project]{op:"thread_update",notes:"메모"}', research_registry).issues


def test_registered_judgment_result_contract(research_registry):
    from pathlib import Path
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime
    data = Path(__file__).resolve().parents[1] / 'data'
    args = json.loads((data / 'ibl_contract_samples.json').read_text())['scripts']['연구판단보기'][0]
    prefix = '$r=[self:script]{op:"run",id:"연구판단보기",args:{selection:$selection}};return '
    for field in ('value', 'bogus'):
        problem, = compile_program(prefix + '$r.' + field, research_registry, args).issues
        assert problem['code'] == 'MISSING_FIELD' and field in problem['message'] and 'html' in problem['message']
    for html in (False, True):
        if html:
            args['selection']['view'] = 'html'
        plan = compile_program(prefix + '[$r.text,$r.missing,$r.html]', research_registry, args)
        assert not plan.issues
        result = Runtime(plan, args).run()
        assert result['success'], result
        text, missing, page = result['value']
        assert text and not missing
        assert page.startswith('<!doctype html>') if html else page == ''
