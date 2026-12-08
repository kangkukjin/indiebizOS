"""끝 단계가 실패한 실행의 봉투는 앞에서 받은 값을 이어 쓰는 법을 앞머리에 말한다 (에피소드 6756·6765).

실행자는 긴 문장의 끝(쓰기·flatten·링크 상한)이 실패하면 앞의 조회를 처음부터 다시 돌렸다. 되읽는 참조는
봉투 끝에 있었고, 호스트 CLI 는 1만 자를 넘는 오류 결과의 가운데를 잘라 앞뒤 5천 자만 남긴다.
"""
import boot_paths  # noqa: F401
import json

import pytest
from test_file_script import ibl  # noqa: F401


@pytest.fixture
def projected(ibl, tmp_path, monkeypatch):
    from model_result_view import project_v2_result
    from supervision_store import TurnStore
    store = TurnStore(tmp_path / 'evidence')
    monkeypatch.setattr('model_result_view.evidence_store', lambda: store)

    def run(code, inputs=None):
        raw = ibl(code, inputs)
        return raw, project_v2_result(raw)
    run.ibl = ibl
    return run


FETCH_THEN_FLATTEN = ('$rows = ["가","나","다","라"] >> [table:each]{ $t = [self:time]{format:"%Y"}; '
                      'return [{k:$it,year:$t,pad:"' + '자료' * 60 + '"},{k:$it,checked:true}] } >> [table:flatten]{field:"rows"}\n'
                      'return $rows')


def test_lead_sits_right_after_error_and_recovers_without_new_calls(projected):
    from model_result_view import resolve_input_refs
    raw, view = projected(FETCH_THEN_FLATTEN)
    assert not raw['success'] and 'flatten' in raw['error'], raw.get('error')
    assert list(view)[:3] == ['success', 'error', 'recover'], list(view)
    lead = view['recover']
    # 값이 남아 있다는 사실, 다시 돌리면 무엇을 다시 하게 되는지, 어디서 이어 쓰는지를 말한다.
    assert '4건(self:time 4건)' in lead['note'] and '전부 다시 합니다' in lead['note']
    assert '다시 실행하지 말고' in lead['note']
    call = lead['failed_call']
    assert call['action'] == 'table:flatten' and call['fields'] == {'items': 'List(4)', 'field': 'Text(4자)'}
    assert '$입력.items 에서 시작해' in call['use'] and '조회 문장은 넣지 않습니다' in call['use']
    # 호스트가 오류 결과의 가운데를 잘라도 남는 자리(앞 5천 자) 안에 참조까지 들어 있다.
    text = json.dumps(view, ensure_ascii=False)
    assert text.index(call['inputs']['입력']['$ref']) < 2500, text.index(call['inputs']['입력']['$ref'])
    # 그 inputs 를 그대로 넘기면 앞에서 받은 값으로 이어 간다 — 조회(self:time)는 다시 일어나지 않는다.
    inputs, _ = resolve_input_refs(call['inputs'])
    again = projected.ibl('return $입력.items >> [table:each]{mode:"flat_map"}{ return $it }', inputs)
    assert again['success'] and len(again['value']) == 8, again
    assert [r['action'] for r in again['recordings']] == []


def test_lead_describes_the_text_a_failed_write_was_given(projected, tmp_path):
    blocked = tmp_path / 'not-a-folder.txt'
    blocked.write_text('x')
    code = ('$rows = ["가","나","다"] >> [table:each]{ $t = [self:time]{format:"%Y"}; return {k:$it,year:$t,pad:"'
            + '자료' * 80 + '"} }\n'
            f'[self:write]{{path:"{blocked}/rows.json",content:json($rows)}}\nreturn len($rows)')
    raw, view = projected(code)
    assert not raw['success'], raw
    call = view['recover']['failed_call']
    assert call['action'] == 'self:write'
    assert call['fields']['path'].startswith('Text(') and call['fields']['content'].startswith('Text(')
    assert '$입력.content' in call['use']


def test_small_failed_arguments_get_the_list_pointer_not_a_false_promise(projected):
    """실패한 호출의 인자에 앞 단계의 값이 실려 있지 않으면 그것을 권하지 않는다."""
    code = ('$a = [self:time]{format:"%Y"}\n$b = [self:time]{format:"%m"}\n$c = [self:time]{format:"%d"}\n'
            '$x = [self:read]{path:"/nonexistent/없는파일.txt"}\nreturn [$a,$b,$c,$x]')
    raw, view = projected(code)
    assert not raw['success'], raw
    lead = view['recover']
    assert 'failed_call' not in lead and 'partial' not in lead
    assert '3건(self:time 3건)' in lead['note'] and 'completed_calls' in lead['note']


@pytest.mark.parametrize('code', [
    '$x = [self:read]{path:"/nonexistent/없는파일.txt"}\nreturn $x',                       # 첫 호출에서 실패
    '$a = [self:time]{format:"%Y"}\n$x = [self:read]{path:"/nonexistent/없는파일.txt"}\nreturn [$a,$x]',  # 앞 값이 한 건뿐
])
def test_no_lead_when_there_is_nothing_worth_recovering(projected, code):
    raw, view = projected(code)
    assert not raw['success'] and 'recover' not in view, view.get('recover')


def test_success_has_no_lead(projected):
    raw, view = projected('$a = [self:time]{format:"%Y"}\nreturn $a')
    assert raw['success'] and 'recover' not in view


def test_root_partial_is_offered_as_inputs(projected, monkeypatch):
    """반복 도중 실패해 부분 결과가 남은 실행: 끝난 행을 참조로 넘겨 이어 간다."""
    from ibl_v2_ir import pack
    from model_result_view import project_v2_result, resolve_input_refs
    rows = [{'url': f'https://example.org/{i}', 'title': '제목 ' * 30} for i in range(3)]
    receipts = [{'action': 'limbs:browser', 'request_hash': str(i), 'value': pack(row)} for i, row in enumerate(rows)]
    receipts.append({'action': 'limbs:browser', 'error': {}, 'arguments': pack({'op': 'content', 'limit': 12000})})
    view = project_v2_result({'edition': 2, 'success': False, 'error': '도구의 원천 결과가 불완전합니다.',
                              'diagnostic': {'code': 'PARTIAL_SOURCE', 'kind': 'partial', 'has_partial': True, 'partial': rows},
                              'partial_wire': {'protocol': 'ibl-value/2', 'data': pack(rows)},
                              'recordings': receipts, 'evidence': []})
    lead = view['recover']
    assert 'failed_call' not in lead  # content 호출의 인자는 작은 설정값뿐이다
    assert lead['partial']['rows'] == 3
    values, _ = resolve_input_refs(lead['partial']['inputs'])
    assert values == {'입력': rows}


def test_masked_failed_arguments_are_not_offered(projected):
    from ibl_v2_ir import pack
    from model_result_view import project_v2_result
    secret = 'sk-test-not-a-real-credential-12345678901234567890'
    receipts = [{'action': 't:read', 'request_hash': str(i), 'value': pack({'n': i})} for i in range(4)]
    receipts.append({'action': 't:send', 'error': {}, 'arguments': pack({'api_key': secret, 'body': '본문 ' * 200})})
    view = project_v2_result({'edition': 2, 'success': False, 'error': '실패', 'diagnostic': {'code': 'FAIL'},
                              'recordings': receipts, 'evidence': []})
    assert secret not in json.dumps(view, ensure_ascii=False)
    assert 'failed_call' not in view['recover'] and 'completed_calls' in view['recover']['note']



def test_note_says_how_little_reuse_would_restore(projected):
    """브라우저 조회처럼 reuse 가 되살리지 못하는 호출이면 그 사실을 건수로 말한다."""
    from ibl_v2_ir import pack
    from model_result_view import project_v2_result
    receipts = [{'action': 'limbs:browser', 'request_hash': str(i), 'value': pack({'title': '제목 ' * 20})} for i in range(6)]
    receipts.append({'action': 'table:flatten', 'error': {}, 'arguments': pack({'items': [['행 ' * 40] for _ in range(6)]})})
    base = {'edition': 2, 'success': False, 'error': 'flatten 실패', 'diagnostic': {'code': 'TOOL'},
            'recordings': receipts, 'evidence': [], 'usage': {'steps': 10, 'rows': 6, 'elapsed_ms': 13900}}
    limited = project_v2_result({**base, 'continuation': {'read_calls': 1, 'state_change_possible': True}})
    assert '6건(limbs:browser 6건, 14초)' in limited['recover']['note']
    assert 'reuse 로는 그중 1건만' in limited['recover']['note']
    none = project_v2_result({**base, 'continuation': {'read_calls': 0}})
    assert 'reuse 로는 되살아나지 않습니다' in none['recover']['note']
    full = project_v2_result({**base, 'continuation': {'read_calls': 6}})
    assert 'reuse 로는' not in full['recover']['note']
