"""글자 뜯기 함수(find·find_all·from_json) — 2026-12-17 언어 개정.

수집한 원문에서 위치를 찾고, 되풀이 덩어리를 행으로 뽑고, 본문 속 JSON 을 값으로 여는 일이 언어에 없어
실행자가 저장본을 셸의 파이썬으로 열던 자리(30일 892건)를 식으로 쓸 수 있게 한다. 라이브 서비스를 건드리지 않는다.
"""
import json

import pytest

ARTICLE = ('언론사 구독 안내. 메인 뉴스판에서 볼 수 있습니다.\n\n코스닥 지수 종가는 전일 대비 22.26포인트(3.15%) 오른 '
           '729.53이다. 기관이 787억원을 순매수하고 외국인은 593억원을 순매도했다.')


def run(source, inputs=None):
    from ibl_v2_compile import compile_program
    from ibl_v2_adapters import load_registry
    from ibl_v2_runtime import Runtime
    plan = compile_program('#!ibl edition=2\n' + source, load_registry())
    return Runtime(plan).run(inputs or {}) if inputs else Runtime(plan).run()


def value(source):
    result = run(source)
    assert result['success'], result
    return result['value']


def text(value):
    return json.dumps(value, ensure_ascii=False)


def test_find_gives_a_slice_position():
    """위치는 len·슬라이스와 같은 관점이라 찾은 자리에서 바로 떼어 읽는다."""
    src = f'$t={text(ARTICLE)}; $at=find($t,"코스닥 지수 종가"); return $at==null ? "" : $t[$at:$at+9]'
    assert value(src) == '코스닥 지수 종가'


def test_find_reports_absence_as_null_and_takes_a_start():
    assert value(f'return find({text(ARTICLE)},"코스피")') is None
    first = value(f'return find({text(ARTICLE)},"억원")')
    assert value(f'return find({text(ARTICLE)},"억원",{first + 1})') > first


def test_find_position_is_nfc_like_len():
    decomposed = '한글'   # '한글'의 첫 글자를 자모로 적은 원문
    assert value(f'return [find({text(decomposed)},"글"), len({text(decomposed)})]') == [1, 2]


def test_unguarded_find_arithmetic_is_rejected_before_running():
    result = run(f'$t={text(ARTICLE)}; $at=find($t,"기관"); return $t[$at:$at+5]')
    assert result['success'] is False and result.get('executed') is False
    assert 'ARITHMETIC' in json.dumps(result, ensure_ascii=False)


def test_find_all_turns_repeats_into_rows():
    rows = value(f'return find_all({text(ARTICLE)},"(?P<amount>[0-9]+)억원")')
    assert [r['named']['amount'] for r in rows] == ['787', '593']
    assert all(ARTICLE[r['start']:r['end']] == r['text'] for r in rows)
    assert value(f'return map(find_all({text(ARTICLE)},"([0-9]+)억원"),($m)=>number($m.groups[0]))') == [787, 593]


def test_find_all_limit_and_no_match():
    assert len(value('return find_all("a1b22c333","[0-9]+",2)')) == 2
    assert value('return find_all("abc","z")') == []


def test_find_all_unmatched_optional_group_is_null():
    assert value('return map(find_all("ab","(a)|(b)"),($m)=>$m.groups)') == [['a', None], [None, 'b']]


@pytest.mark.parametrize('source,code', [
    ('return find_all("abc","[0-9")', 'PATTERN'),
    ('return find_all("abc","x*")', 'EMPTY_PATTERN'),
    ('return find("abc","")', 'EMPTY_PATTERN'),
    ('return from_json("앞글 {\\"a\\":1}")', 'JSON_TEXT'),
    ('return from_json("[1,NaN]")', 'JSON_TEXT'),
    ('return from_json("{\\"a\\":1,\\"a\\":2}")', 'JSON_TEXT'),
])
def test_bad_input_fails_with_a_named_reason(source, code):
    result = run(source)
    assert result['success'] is False
    assert code in json.dumps(result, ensure_ascii=False)


def test_from_json_opens_json_embedded_in_a_page():
    """본문 속 스크립트의 JSON: 구간을 떼어(find_all) 값으로 연다(from_json)."""
    html = '<p>가</p><script id="__NEXT_DATA__" type="application/json">{"props":{"items":[{"price":1200}]}}</script>'
    src = (f'$m=find_all({text(html)},"(?s)<script id=\\"__NEXT_DATA__\\"[^>]*>(.*?)</script>",1); '
           'return from_json($m[0].groups[0]).props.items[0].price')
    assert value(src) == 1200


def test_other_language_names_point_to_these_functions():
    from common.expression_ops import unknown_builtin_message
    assert 'find_all' in unknown_builtin_message('findall')
    assert 'from_json' in unknown_builtin_message('parse_json')
    assert 'find' in unknown_builtin_message('index_of')
