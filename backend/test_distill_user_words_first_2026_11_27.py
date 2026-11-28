"""증류 입력 예산: 구획마다 따로 잰다. 실행 근거가 길어도 사용자의 말이 빠지지 않고, 넘치는 구획은 닫힌 단위로 골라 담는다(ep6736)."""
import json

import boot_paths  # noqa: F401

import unified_distill as ud
from distill_memory_adapters import fit_deep, fit_forage


def v2(code):
    return '#!ibl edition=2\n' + code


def execution(codes):
    return {'source_calls': codes, 'user_message': '정리가 먼저다', 'rows': [
        {'id': i, 'code': c, 'tool_call_index': i, 'statement_index': 1}
        for i, c in enumerate(codes, 1)], 'comparison_examples': [],
        'outcome': {'goal_evaluation': None, 'call_results': [
            {'tool_call_index': i, 'excerpt': '확인'} for i in range(1, len(codes) + 1)]}}


def deep(units=3, memory='기억', tree='- 가지'):
    return {'eligible': True, 'utterance': '이 연구는 내 의도와 다르다. 정리가 먼저다.',
            'units': [{'id': i, 'text': f'사용자의 말 {i}', 'eligible': True} for i in range(1, units + 1)],
            'allowed_ids': list(range(1, units + 1)), 'omitted_ids': [],
            'queries': [{'unit_id': i, 'existing_ids': [100 + i]} for i in range(1, units + 1)],
            'known': [{'id': 100 + i, 'content': memory, 'version': f'v{i}'} for i in range(1, units + 1)],
            'tree': tree, 'reason': 'ready'}


def forage(results, declared=()):
    observations = [{'id': i, 'source_kind': 'tool_observation', 'input': {}, 'result': text,
                     'addresses': [f'/자료/{i}/글.md'], 'extracted_addresses': [], 'source_evidence': [],
                     'sha256': str(i)} for i, text in enumerate(results, 1)]
    declarations = [{'id': 90 + i, 'text': text, 'eligible': True, 'addresses': [f'/선언/{i}/글.md']}
                    for i, text in enumerate(declared, 1)]
    addresses = {loc: {'body': 'mac', 'mtime_ns': None}
                 for row in observations + declarations for loc in row['addresses']}
    known = [{'id': 500 + i, 'body': 'mac', 'locus': f'/자료/{i}', 'claim': f'자료 {i}의 관습', 'version': 'v'}
             for i in range(1, len(results) + 1)]
    return {'eligible': True, 'observations': observations, 'declarations': declarations,
            'addresses': addresses, 'known': known, 'omitted_ids': []}


def prepared(**sections):
    return {'snapshot': {}, 'skip_reasons': {}, 'sections': sections}


def alone(kind, section, omitted=()):
    view = {'snapshot': {}, 'skip_reasons': {}, 'sections': {kind: section}, 'omitted_context': list(omitted)}
    return len((ud.SYSTEM_PROMPT + json.dumps(ud.model_input(view), ensure_ascii=False)).encode())


def within_budget(fitted):
    """구획 하나하나는 예산 안, 전체는 구획 예산의 합 안."""
    system = len(ud.SYSTEM_PROMPT.encode())
    kept = fitted['sections']
    assert all(alone(kind, section, fitted['omitted_context']) <= ud.MAX_INPUT_BYTES for kind, section in kept.items())
    assert fitted['input_bytes'] <= system + len(kept) * (ud.MAX_INPUT_BYTES - system)
    return True


def many_calls(count=14, width=2600):
    return [v2(f'$자료{i} = [sense:search]{{query:"{"가" * width}{i}"}}\nreturn $자료{i}.items') for i in range(count)]


def test_long_execution_does_not_push_out_the_users_words():
    # 실행 원문만으로 예산이 몇 번은 찬다. 한 예산을 나눠 쓰던 때는 사용자 원문이 통째로 빠졌다.
    codes = many_calls()
    assert alone('execution', execution(codes)) > ud.MAX_INPUT_BYTES * 3
    only_execution = ud.fit_input(prepared(execution=execution(codes)))['sections']['execution']
    fitted = ud.fit_input(prepared(execution=execution(codes), deep=deep()))
    kept = fitted['sections']
    assert kept['deep'] == deep() and not fitted['skip_reasons']
    assert kept['execution'] == only_execution  # 실행 근거는 사용자 원문이 있든 없든 같은 원문을 고른다
    assert kept['execution']['partial_selection'] and len(kept['execution']['rows']) == 2
    assert all(row['code'] in codes for row in kept['execution']['rows'])  # 원문은 자르지 않는다
    visible = ud.model_input(fitted)['sections']
    assert [u['text'] for u in visible['deep']['units']] == ['사용자의 말 1', '사용자의 말 2', '사용자의 말 3']
    assert within_budget(fitted) and fitted['input_bytes'] > ud.MAX_INPUT_BYTES


def test_sections_that_fit_are_carried_whole():
    codes = [v2('$자료 = [sense:search]{query:"자료"}\nreturn $자료.items')]
    whole = {'execution': execution(codes), 'deep': deep(), 'forage': forage(['가' * 300])}
    fitted = ud.fit_input(prepared(**whole))
    assert fitted['sections'] == whole and not fitted['skip_reasons'] and fitted['omitted_context'] == []
    assert fitted['input_bytes'] <= ud.MAX_INPUT_BYTES


def test_users_words_larger_than_the_budget_keep_the_units_that_fit():
    # 대조할 기존 기억이 커서 구획이 혼자서도 예산을 넘는다. 옛 코드는 구획을 통째로 뺐다.
    section = deep(units=4, memory='기' * 2500, tree='- 가지\n' * 400)
    assert alone('deep', section, ['deep.tree']) > ud.MAX_INPUT_BYTES
    fitted = ud.fit_input(prepared(deep=section))
    kept = fitted['sections']['deep']
    assert kept['allowed_ids'] == [1, 2] and kept['omitted_ids'] == [3, 4]
    assert [q['unit_id'] for q in kept['queries']] == [1, 2]
    assert [r['id'] for r in kept['known']] == [101, 102]
    assert all(r['content'] == '기' * 2500 for r in kept['known'])  # 기억 전문은 자르지 않는다
    assert fitted['omitted_context'] == ['deep.tree'] and fitted['input_bytes'] <= ud.MAX_INPUT_BYTES
    assert [u['id'] for u in ud.model_input(fitted)['sections']['deep']['units']] == [1, 2]
    assert section['allowed_ids'] == [1, 2, 3, 4]  # 준비된 원본은 그대로


def test_one_unit_that_cannot_fit_is_skipped_and_a_later_one_kept():
    section = deep(units=3)
    section['known'][0]['content'] = '기' * 9000  # 첫 단위의 대조 기억만 예산을 넘는다
    fitted = ud.fit_input(prepared(deep=section))
    kept = fitted['sections']['deep']
    assert kept['allowed_ids'] == [2, 3] and kept['omitted_ids'] == [1]
    assert [r['id'] for r in kept['known']] == [102, 103]


def test_users_words_that_never_fit_leave_the_reason():
    fitted = ud.fit_input(prepared(deep=deep(units=1, memory='기' * 9000)))
    assert fitted['sections'] == {}
    assert fitted['skip_reasons'] == {'deep': 'complete_section_exceeds_input_budget'}


def test_observations_that_fit_are_kept_with_their_known_claims():
    section = forage(['가' * 1500, '나' * 1500, '다' * 1500, '라' * 1500], declared=['자료는 /선언/1/글.md 에 둔다'])
    assert alone('forage', section) > ud.MAX_INPUT_BYTES
    fitted = ud.fit_input(prepared(forage=section))
    kept = fitted['sections']['forage']
    ids = [row['id'] for row in kept['observations']]
    assert ids == [1, 2, 3] and kept['omitted_ids'] == [4]
    assert [row['id'] for row in kept['declarations']] == [91]  # 사용자의 공간 선언은 남는다
    assert set(kept['addresses']) == {f'/자료/{i}/글.md' for i in ids} | {'/선언/1/글.md'}
    assert [r['id'] for r in kept['known']] == [500 + i for i in ids]
    assert all(len(row['result']) == 1500 for row in kept['observations'])  # 관측 결과는 자르지 않는다
    assert fitted['input_bytes'] <= ud.MAX_INPUT_BYTES


def test_one_kind_does_not_decide_whether_another_is_seen():
    # 세 구획이 저마다 예산을 넘는다. 어느 것도 다른 것 때문에 빠지지 않고, 제 몫만큼 골라 담긴다.
    codes = many_calls()
    spatial = forage(['가' * 1500, '나' * 1500, '다' * 1500, '라' * 1500])
    words = deep(units=4, memory='기' * 2500)
    fitted = ud.fit_input(prepared(execution=execution(codes), deep=words, forage=spatial))
    kept = fitted['sections']
    assert list(kept) == ['execution', 'deep', 'forage'] and not fitted['skip_reasons']
    for kind, section in (('execution', execution(codes)), ('deep', words), ('forage', spatial)):
        assert kept[kind] == ud.fit_input(prepared(**{kind: section}))['sections'][kind]
    assert within_budget(fitted)


def test_observations_leave_the_reason_when_none_of_them_fits():
    codes = many_calls()
    fitted = ud.fit_input(prepared(execution=execution(codes), deep=deep(), forage=forage(['가' * 6000])))
    assert list(fitted['sections']) == ['execution', 'deep']
    assert fitted['skip_reasons'] == {'forage': 'complete_section_exceeds_input_budget'}


def test_fitters_return_nothing_when_nothing_fits():
    assert fit_deep(deep(), lambda section: False) is None
    assert fit_forage(forage(['가']), lambda section: False) is None
    assert fit_forage(forage(['가'], declared=['선언 /선언/1/글.md']), lambda section: False) is None
